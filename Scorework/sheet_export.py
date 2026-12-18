"""Engrave, export and audition a sheet draft without changing a session source."""

from __future__ import annotations

import collections
from pathlib import Path
import xml.etree.ElementTree as ET

import mido
import sheet_model as sm

Q = sm.PPQ
NAMES = {
    3840: "whole",
    1920: "half",
    960: "quarter",
    480: "eighth",
    240: "16th",
    120: "32nd",
    60: "64th",
}
LEVELS = dict(
    ppp=32, pp=42, p=52, mp=61, mf=73, f=86, ff=100, fff=115, sf=102, sfz=106, fp=89
)


def elem(parent, tag, text=None, **attributes):
    result = ET.SubElement(
        parent, tag, {k.replace("_", "-"): str(v) for k, v in attributes.items()}
    )
    if text is not None:
        result.text = str(text)
    return result


def lane_groups(notes):
    """Allocate extra voices only where independent durations overlap."""
    lanes = collections.defaultdict(list)
    until = {}
    for n in sorted(notes, key=sm.note_order):
        choice = (n["voice"], 0)
        while choice in until and until[choice] > n["at"]:
            previous = lanes[choice][-1]
            if n["dur"] and previous["at"] == n["at"] and previous["dur"] == n["dur"]:
                break
            choice = (choice[0], choice[1] + 1)
        lanes[choice].append(n)
        until[choice] = n["at"] + n["dur"]
    for i, ((voice, part), items) in enumerate(sorted(lanes.items())):
        yield (voice + part * 16 if voice > 0 else 1 + i), items


def duration(note, d, voice, staff, grace_type=None, accidental=None):
    if d:
        elem(note, "duration", d)
    elem(note, "voice", voice)
    base, dots, triple = sm.duration_type(d)
    elem(note, "type", grace_type or NAMES[base])
    for _ in range(dots):
        elem(note, "dot")
    if accidental is not None:
        elem(
            note,
            "accidental",
            {-2: "flat-flat", -1: "flat", 0: "natural", 1: "sharp", 2: "double-sharp"}[
                accidental
            ],
        )
    if triple and d:
        mod = elem(note, "time-modification")
        elem(mod, "actual-notes", 3)
        elem(mod, "normal-notes", 2)
    if staff is not None:
        elem(note, "staff", staff + 1)


def write_key(attr, fifths, minor):
    key = elem(attr, "key")
    elem(key, "fifths", fifths)
    elem(key, "mode", "minor" if minor else "major")


def rest(measure, from_, to, voice, staff, full=False, hide=False, changes=None):
    # The first voice writes shared key changes, even inside a silent bar.
    # Sustained notes are already split at those ticks by sm.segments.
    while changes and changes[0]["at"] <= to:
        change = changes.popleft()
        rest(measure, from_, change["at"], voice, staff)
        write_key(elem(measure, "attributes"), change["key"], change["minor"])
        from_ = change["at"]
        full = False
    if full:
        note = elem(measure, "note")
        elem(note, "rest", measure="yes")
        elem(note, "duration", to - from_)
        elem(note, "voice", voice)
        elem(note, "staff", staff + 1)
        return
    for start, length in sm.rest_spans(from_, to):
        if hide:
            item = elem(measure, "forward")
            elem(item, "duration", length)
            elem(item, "voice", voice)
            elem(item, "staff", staff + 1)
        else:
            note = elem(measure, "note")
            elem(note, "rest")
            duration(note, length, voice, staff)


def connection_map(data):
    links = collections.defaultdict(list)
    starts, ends = set(), set()
    for a, b in data["ties"]:
        starts.add(a)
        ends.add(b)
    # MusicXML serializes one staff at a time. Two slurs sharing a bar
    # need distinct numbers even if the second starts after the first ends.
    notes = {n["id"]: n for n in data["notes"]}
    busy = {}
    for a, b in sorted(data["slurs"], key=lambda pair: notes[pair[0]]["at"]):
        start_bar = sm.bar_index(data, notes[a]["at"])
        number = next((i for i in range(1, 17) if busy.get(i, -1) < start_bar), None)
        if number is None:
            raise ValueError("Too many overlapping slurs for one MusicXML measure.")
        busy[number] = sm.bar_index(data, notes[b]["at"])
        links[a].append(("start", number))
        links[b].append(("stop", number))
    beams = {}
    for group in data["beams"]:
        for i, k in enumerate(group):
            beams[k] = (
                "begin" if not i else "end" if i == len(group) - 1 else "continue"
            )
    return starts, ends, links, beams


def pitch_note(measure, n, voice, chord, connections, beam=None):
    starts, ends, links, beams = connections
    uid = n["id"]
    step = n["step"]
    note = elem(measure, "note")
    if not n["dur"]:
        elem(note, "grace", slash="yes")
    if chord:
        elem(note, "chord")
    p = elem(note, "pitch")
    elem(p, "step", sm.STEPS[step % 7])
    if n["alter"]:
        elem(p, "alter", n["alter"])
    elem(p, "octave", step // 7 - 1)
    duration(
        note, n["dur"], voice, n["staff"], n.get("grace_type"), n.get("printed_alter")
    )
    types = []
    if n["inward"] or uid in ends:
        types.append("stop")
    if n["outward"] or uid in starts:
        types.append("start")
    for k in types:
        note.insert(list(note).index(note.find("voice")), ET.Element("tie", type=k))
    if beam and not chord and not n["inward"]:
        elem(note, "beam", beam, number=1)
    slurs = links.get(uid, []) if not n["inward"] else []
    if types or slurs or n.get("marks"):
        notations = elem(note, "notations")
        for k in types:
            elem(notations, "tied", type=k)
        for k, num in sorted(slurs, key=lambda item: item[0] != "stop"):
            elem(notations, "slur", type=k, number=num)
        marks = set(n.get("marks", []))
        if "fermata" in marks:
            elem(notations, "fermata")
            marks.remove("fermata")
        if "trill-mark" in marks:
            elem(elem(notations, "ornaments"), "trill-mark")
            marks.remove("trill-mark")
        if marks:
            arts = elem(notations, "articulations")
            for tag in sorted(marks):
                if tag in sm.ARTICULATIONS:
                    elem(arts, tag)
    if n.get("lyric"):
        words = elem(note, "lyric")
        elem(words, "text", n["lyric"])


def directions(measure, bar, marks):
    for mark in marks:
        kind = mark["kind"]
        label = mark["text"]
        start = mark["at"] - bar["at"]
        if kind == "chord":
            ch = elem(measure, "harmony")
            root = elem(ch, "root")
            elem(
                root,
                "root-step",
                label[0].upper() if label[:1].upper() in sm.STEPS else "C",
            )
            flat = label[1:2] in ("b", "♭")
            sharp = label[1:2] in ("#", "♯")
            if sharp or flat:
                elem(root, "root-alter", 1 if sharp else -1)
            tail = label[2 if flat or sharp else 1 :]
            ctype = {
                "": "major",
                "m": "minor",
                "7": "dominant",
                "m7": "minor-seventh",
                "maj7": "major-seventh",
                "dim": "diminished",
                "sus4": "suspended-fourth",
                "aug": "augmented",
            }.get(tail, "other")
            chord_type = elem(ch, "kind", ctype)
            if tail:
                chord_type.set("text", tail)
            if start:
                elem(ch, "offset", start)
            elem(ch, "staff", mark["staff"] + 1)
            continue
        direct = elem(
            measure,
            "direction",
            placement="below" if kind in ("dynamics", "pedal", "wedge") else "above",
        )
        typ = elem(direct, "direction-type")
        if kind == "dynamics" and label in LEVELS:
            elem(elem(typ, "dynamics"), label)
        elif kind == "tempo":
            met = elem(typ, "metronome")
            elem(met, "beat-unit", "quarter")
            elem(met, "per-minute", f"{float(label):g}")
        elif kind in ("pedal", "wedge", "octave-shift"):
            ET.SubElement(typ, kind, mark.get("attrs", {"type": label}))
        elif kind == "section":
            elem(typ, "rehearsal", label)
        else:
            elem(typ, "words", label)
        if start:
            elem(direct, "offset", start)
        elem(direct, "staff", mark["staff"] + 1)
        if kind == "tempo":
            elem(direct, "sound", tempo=label)


def band_xml(data, path):
    """Write independent, named MusicXML parts with a playable drum kit."""
    doc = None
    for i, staff in enumerate(data["staffs"]):
        drum = staff["kit"]
        part_id = f"P{i + 1}"
        notes = [dict(n, staff=0, voice=1) for n in data["notes"] if n["staff"] == i]
        ids = {n["id"] for n in notes}
        links = {
            k: [g for g in data[k] if ids.issuperset(g)]
            for k in ("slurs", "ties", "beams")
        }
        # Reserve a voice until the end of each original event. Reassigning
        # voices after splitting measures can strand one end of a tie.
        following = dict(links["ties"])
        joined = set(following.values())
        index = {n["id"]: n for n in notes}
        groups = {}
        for n in notes:
            uid = n["id"]
            if uid in joined:
                continue
            chain = [uid]
            while chain[-1] in following:
                if following[chain[-1]] in chain:
                    raise ValueError("Check the loop in the tied notes.")
                chain.append(following[chain[-1]])
            end = index[chain[-1]]
            groups[uid] = (dict(n, dur=end["at"] + end["dur"] - n["at"]), chain)
        lanes = lane_groups([group[0] for group in groups.values()])
        for voice, (_, members) in enumerate(lanes, 1):
            for n in members:
                for uid in groups[n["id"]][1]:
                    index[uid]["voice"] = voice
        bars = [
            dict(
                b, clefs=["G2" if drum else b["clefs"][i]], key=0 if drum else b["key"]
            )
            for b in data["bars"]
        ]
        sub = dict(
            data,
            band=False,
            staffs=[dict(staff, voice=1)],
            bars=bars,
            notes=notes,
            marks=[],
            part_name=staff["name"],
            **links,
        )
        node = musicxml(sub, None)
        entry = node.find("part-list/score-part")
        part = node.find("part")
        entry.set("id", part_id)
        part.set("id", part_id)
        elem(entry, "part-abbreviation", staff["name"])
        if doc is None:
            doc = node
        else:
            doc.find("part-list").append(entry)
            doc.append(part)
            for m in part.findall("measure"):
                for d in m.findall("direction"):
                    m.remove(d)
        if drum:
            for clef in part.iter("clef"):
                clef.find("sign").text = "percussion"
                clef.find("line").text = "3"
            for value, name in sm.KIT.values():
                instrument = elem(entry, "score-instrument", id=f"{part_id}-D{value}")
                elem(instrument, "instrument-name", name)
            for value, name in sm.KIT.values():
                inst = elem(entry, "midi-instrument", id=f"{part_id}-D{value}")
                elem(inst, "midi-channel", 10)
                elem(inst, "midi-unpitched", value + 1)
            for note in part.iter("note"):
                p = note.find("pitch")
                if p is None:
                    continue
                step = sm.STEPS.index(p.findtext("step")) + 7 * (
                    1 + int(p.findtext("octave"))
                )
                key = sm.KIT[step][0]
                p.tag = "unpitched"
                p.find("step").tag = "display-step"
                p.find("octave").tag = "display-octave"
                for tag in ("accidental",):
                    for child in note.findall(tag):
                        note.remove(child)
                note.insert(
                    list(note).index(note.find("voice")),
                    ET.Element("instrument", id=f"{part_id}-D{key}"),
                )
                if key in (42, 44, 46, 49, 51, 55):
                    head = ET.Element("notehead")
                    head.text = "x"
                    note.insert(list(note).index(note.find("staff")), head)
        else:
            instrument = elem(entry, "score-instrument", id=part_id + "-I1")
            elem(instrument, "instrument-name", staff["name"])
            inst = elem(entry, "midi-instrument", id=part_id + "-I1")
            elem(inst, "midi-channel", i + 1)
            elem(inst, "midi-program", staff["program"] + 1)
            if staff.get("transpose"):
                tr = elem(part.find("measure/attributes"), "transpose")
                elem(tr, "diatonic", 0)
                elem(tr, "chromatic", 0)
                elem(tr, "octave-change", staff["transpose"] // 12)
    ET.ElementTree(doc).write(path, encoding="utf-8", xml_declaration=True)


def signature(data, bar):
    return bar["key"], bar.get("minor", data.get("minor", False))


def musicxml(data, path):
    if data.get("band"):
        return band_xml(data, path)
    root = ET.Element("score-partwise", version="4.0")
    elem(elem(root, "work"), "work-title", data["title"])
    idn = elem(root, "identification")
    if data.get("creator"):
        elem(idn, "creator", data["creator"], type="arranger")
    elem(elem(idn, "encoding"), "software", "Scorework")
    entry = elem(elem(root, "part-list"), "score-part", id="P1")
    elem(entry, "part-name", data.get("part_name", "Lead sheet"))
    part = elem(root, "part", id="P1")
    tracks = collections.defaultdict(list)
    for i, n in sm.segments(data, data["notes"]):
        tracks[i, n["staff"]].append(n)
    annotations = collections.defaultdict(list)
    for mark in data["marks"]:
        annotations[sm.bar_index(data, mark["at"])].append(mark)
    if not any(t["kind"] == "tempo" for t in annotations[0]):
        annotations[0].insert(
            0, dict(kind="tempo", text=str(data["bpm"]), at=0, staff=0)
        )
    connections = connection_map(data)
    prev = {}
    for i, bar in enumerate(data["bars"]):
        m = elem(part, "measure", number=bar["number"])
        if bar.get("implicit"):
            m.set("implicit", "yes")
        prior = (prev.get("key_changes") or [prev])[-1]
        key_changed = not prev or signature(data, bar) != signature(data, prior)
        if key_changed or any(bar[k] != prev.get(k) for k in ("meter", "clefs")):
            attr = elem(m, "attributes")
            if not i:
                elem(attr, "divisions", Q)
            if key_changed:
                write_key(attr, *signature(data, bar))
            if bar["meter"] != prev.get("meter"):
                meter = elem(attr, "time")
                elem(meter, "beats", bar["meter"][0])
                elem(meter, "beat-type", bar["meter"][1])
            if not i and len(data["staffs"]) > 1:
                elem(attr, "staves", len(data["staffs"]))
            if bar["clefs"] != prev.get("clefs"):
                for staff, kind in enumerate(bar["clefs"]):
                    clef = elem(attr, "clef", number=staff + 1)
                    elem(clef, "sign", kind[0])
                    elem(clef, "line", kind[1:])
        directions(m, bar, annotations[i])
        start = bar["at"]
        stop = start + bar["dur"]
        first = True
        changes = bar.get("key_changes", ())
        pending = collections.deque(changes)
        for staff, definition in enumerate(data["staffs"]):
            sm.printed_accidentals(
                tracks[i, staff], bar["key"], connections[1], changes
            )
            lanes = list(lane_groups(tracks[i, staff])) or [(definition["voice"], [])]
            for j, (voice, notes) in enumerate(lanes):
                if not first:
                    elem(elem(m, "backup"), "duration", bar["dur"])
                first = False
                at = start
                last = None
                # Only the chord's first pitch can carry its beam. An edit
                # can put a lower chord tone before the former beam anchor.
                beaming = {
                    (n["at"], n["dur"]): connections[3][n["id"]]
                    for n in notes
                    if n["id"] in connections[3] and not n["inward"]
                }
                for n in notes:
                    chord = bool(n["dur"] and n["at"] == last)
                    if not chord:
                        rest(m, at, n["at"], voice, staff, hide=j > 0, changes=pending)
                        last = n["at"] if n["dur"] else None
                        at = n["at"] + n["dur"]
                    pitch_note(
                        m,
                        n,
                        voice,
                        chord,
                        connections,
                        beaming.get((n["at"], n["dur"])),
                    )
                rest(
                    m, at, stop, voice, staff, full=not notes, hide=j > 0,
                    changes=pending,
                )
        if i == len(data["bars"]) - 1:
            elem(elem(m, "barline", location="right"), "bar-style", "light-heavy")
        prev = bar
    if path is None:
        return root
    ET.ElementTree(root).write(path, encoding="utf-8", xml_declaration=True)


def audible(data):
    """Merge contiguous ties and retain articulations in the listening copy."""
    after = dict(data["ties"])
    starts = set(after.values())
    notes = {n["id"]: n for n in data["notes"]}
    marks = sorted(
        (m for m in data["marks"] if m["kind"] == "dynamics"), key=lambda m: m["at"]
    )
    imark = 0
    velocity = 73
    for n in sorted(notes.values(), key=sm.note_order):
        if n["id"] in starts:
            continue
        while imark < len(marks) and marks[imark]["at"] <= n["at"]:
            velocity = LEVELS.get(marks[imark]["text"], velocity)
            imark += 1
        length = n["dur"]
        uid = n["id"]
        while uid in after:
            uid = after[uid]
            length += notes[uid]["dur"]
        accent = n.get("marks", [])
        strength = n.get("velocity", velocity) + 18 * (
            "accent" in accent or "strong-accent" in accent
        )
        start = n["at"]
        if not length:
            length = 78
            start = max(0, start + length * n.get("grace", -1))
            strength -= 15
        fraction = (
            0.36
            if "staccatissimo" in accent
            else 0.52
            if "staccato" in accent
            else 1.0
            if "tenuto" in accent
            else 0.968
        )
        stop = start + max(1, round(length * fraction))
        value = sm.sounding(data, n)
        staff = n["staff"]
        if "trill-mark" in accent and length > 240:
            step = n["step"] + 1
            alt = (
                value
                if sm.channel(data, staff) == 9
                else sm.pitch(step, sm.key_alter(step, sm.key_at(data, start)))
                + data["staffs"][staff].get("transpose", 0)
            )
            if alt <= 127:
                for i, t in enumerate(range(start, stop, 120)):
                    yield (
                        t,
                        min(stop, t + 120),
                        value if i % 2 == 0 else alt,
                        staff,
                        min(127, strength),
                    )
                continue
        yield start, stop, value, staff, min(127, strength)


def track(events):
    result = mido.MidiTrack()
    last = 0
    for t, order, event in sorted(events, key=lambda e: (e[0], e[1])):
        result.append(event.copy(time=t - last))
        last = t
    return result


def midi(data, path, *, preview=False):
    """Use musical ticks for exchange. The audition follows the recording clock."""
    file = mido.MidiFile(ticks_per_beat=Q)
    control = []
    total = sm.end_time(data)
    if preview:

        def clock(tick):
            return round(2 * Q * sm.seconds(data, tick))

        control.append((0, 0, mido.MetaMessage("set_tempo", tempo=500000)))
    else:

        def clock(tick):
            return tick

        points = data["times"]["score"]
        for (t, a), (s, b) in zip(points, points[1:]):
            if t >= total:
                break
            tempo = sm.limit(round(1e6 * Q * (b - a) / (s - t)), 1, 0xFFFFFF)
            control.append((t, 0, mido.MetaMessage("set_tempo", tempo=tempo)))
        from sheet_read import MINOR, KEYS

        prev = {}
        last_key = None
        for bar in data["bars"]:
            t = bar["at"]
            if bar["meter"] != prev.get("meter"):
                n, d = bar["meter"]
                if d > 0 and d & (d - 1) == 0:
                    control.append(
                        (
                            t,
                            1,
                            mido.MetaMessage(
                                "time_signature", numerator=n, denominator=d
                            ),
                        )
                    )
            for change in (bar, *bar.get("key_changes", ())):
                fifths, minor = signature(data, change)
                key = (MINOR if minor else KEYS)[fifths + 7]
                if key != last_key:
                    control.append(
                        (change["at"], 1, mido.MetaMessage("key_signature", key=key))
                    )
                    last_key = key
            prev = bar
    control.append((clock(total), 10, mido.MetaMessage("end_of_track")))
    file.tracks.append(track(control))
    by_staff = collections.defaultdict(list)
    for start, stop, value, staff, level in audible(data):
        by_staff[staff].append((start, stop, value, level))
    for staff, definition in enumerate(data["staffs"]):
        events = [
            (
                0,
                -2,
                mido.MetaMessage(
                    "track_name",
                    name=definition["name"].encode("ascii", "replace").decode(),
                ),
            ),
            (
                0,
                -1,
                mido.Message(
                    "program_change",
                    channel=sm.channel(data, staff),
                    program=sm.limit(definition["program"], 0, 127),
                ),
            ),
        ]
        # Avoid stuck or prematurely released notes on a retrigger.
        next_at = {}
        for start, stop, value, level in sorted(by_staff[staff], reverse=True):
            left = clock(start)
            right = min(clock(stop), next_at.get(value, 10**18))
            if right <= left and value in next_at and next_at[value] == left:
                continue
            events.append(
                (
                    left,
                    2,
                    mido.Message(
                        "note_on",
                        channel=sm.channel(data, staff),
                        note=value,
                        velocity=level,
                    ),
                )
            )
            events.append(
                (
                    max(left + 1, right),
                    1,
                    mido.Message(
                        "note_off",
                        channel=sm.channel(data, staff),
                        note=value,
                        velocity=0,
                    ),
                )
            )
            next_at[value] = left
        if data.get("part_name") == "Piano":
            for m in data["marks"]:
                if m["kind"] == "pedal":
                    t = clock(m["at"])
                    if m["text"] in ("change", "stop"):
                        events.append(
                            (
                                t,
                                0,
                                mido.Message(
                                    "control_change",
                                    channel=sm.channel(data, staff),
                                    control=64,
                                    value=0,
                                ),
                            )
                        )
                    if m["text"] in ("change", "start"):
                        events.append(
                            (
                                t,
                                1,
                                mido.Message(
                                    "control_change",
                                    channel=sm.channel(data, staff),
                                    control=64,
                                    value=96,
                                ),
                            )
                        )
        events.append(
            (
                clock(total),
                5,
                mido.Message(
                    "control_change",
                    channel=sm.channel(data, staff),
                    control=64,
                    value=0,
                ),
            )
        )
        file.tracks.append(track(events))
    file.save(path)


def events(data, base):
    old = {n["id"]: n for n in base["notes"]}
    now = {n["id"]: n for n in data["notes"]}
    items = []
    for n in sorted(now.values(), key=sm.note_order):
        start = n["at"]
        state = (
            "added"
            if n["id"] not in old
            else "moved or changed"
            if old[n["id"]] != n
            else "original"
        )
        items.append(
            {
                **n,
                "midi": sm.sounding(data, n),
                "start_seconds": round(sm.seconds(data, start), 6),
                "end_seconds": round(sm.seconds(data, start + n["dur"]), 6),
                "state": state,
            }
        )
    return {**data, "notes": items, "removed": sorted(old.keys() - now.keys())}


def render(data, folder, base=None):
    import engine

    folder = Path(folder)
    audition = folder / ".playback.mid"
    midi(data, audition, preview=True)
    engine.synth(audition, folder / "Listen.flac")
    audition.unlink()
    if base is not None:
        midi(data, folder / "Score.mid")
        musicxml(data, folder / "Score.musicxml")
        sm.atomic(folder / "Events.json", events(data, base))
        engine.pdf(
            folder / "Score.musicxml",
            folder / "Score.pdf",
            pedals=data.get("show_pedal", False),
        )
