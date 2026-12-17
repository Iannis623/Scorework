"""Editable band parts from a local generated arrangement.

The staff uses musical time. Each note also has a stable link to its event
in seconds. A change to notation never requantizes an untouched performance.
"""

from __future__ import annotations

import collections
import json
import math
from pathlib import Path
import re
import statistics

import sheet_model as sm

Q = sm.PPQ
# Guitar and bass are written an octave above concert pitch.
PARTS = (
    ("guitar", "Guitar", "G2", 29, -12),
    ("other", "Keys", "G2", 61, 0),
    ("piano", "Piano", "G2", 0, 0),
    ("bass", "Bass", "F4", 34, -12),
    ("drums", "Drums", "P3", 0, 0),
)
NAMES = {k: label for k, label, *_ in PARTS}
TIME_GRID = Q // 4
SOUND_MARKS = {
    "accent",
    "strong-accent",
    "staccato",
    "staccatissimo",
    "tenuto",
    "trill-mark",
}


def metadata(session):
    from sheet_read import abc_key

    title = session.name.rsplit(" · ", 1)[0]
    meter = [4, 4]
    key, minor = 0, False
    try:
        with (session / "Lead sheet.abc").open(encoding="utf-8", errors="replace") as f:
            headers = f.read(4096)
        for tag, text in re.findall(r"^([MTK]):([^\n]+)", headers, re.M):
            if tag == "T":
                title = text.strip()[:140] or title
            elif tag == "M" and re.fullmatch(r"\s*\d+/\d+\s*", text):
                top, bottom = map(int, text.strip().split("/"))
                if 1 <= top <= 16 and bottom in (2, 4, 8, 16):
                    meter = [top, bottom]
            elif tag == "K":
                key = abc_key(text)
                minor = text.strip().split()[0].endswith(("m", "min"))
                break
    except (OSError, ValueError, IndexError):
        pass
    return title, meter, key, minor


def clocks(root, duration, bpm, measure):
    beat = 60.0 / bpm
    try:
        raw = json.loads((root / "Song review.json").read_text()).get(
            "beat_seconds", []
        )
        beats = [float(t) for t in raw]
    except (OSError, TypeError, AttributeError, ValueError, OverflowError):
        beats = []
    if (
        len(beats) < 2
        or abs(beats[0]) > 0.02
        or abs(beats[-1] - duration) > max(1.6, 2.1 * beat)
        or not all(
            0.018 < b - a < 6 and math.isfinite(a + b) for a, b in zip(beats, beats[1:])
        )
        or abs(beat * (len(beats) - 1) / duration - 1.0) > 0.32
    ):
        beats = []
    if beats:
        beats[0] = 0.0
        audio = [[i * Q, t] for i, t in enumerate(beats)]
        end_tick = round((len(beats) - 1) * Q + max(0, duration - beats[-1]) * Q / beat)
    else:
        audio = [[0, 0.0]]
        end_tick = round(duration / beat * Q)
    count = max(1, math.ceil(end_tick / measure))
    end = count * measure
    if end > audio[-1][0]:
        audio.append([end, audio[-1][1] + (end - audio[-1][0]) * beat / Q])
    return {"audio": audio, "score": [[0, 0.0], [end, end * beat / Q]]}, count


def source_data(source):
    raw = json.loads(Path(source).read_text())
    if not isinstance(raw, dict) or not isinstance(raw.get("notes"), dict):
        raise ValueError("This arrangement has no editable instrument events.")
    rate = int(raw.get("sample_rate", 44100))
    length = int(raw.get("frames", 0))
    if rate != 44100 or not 0 < length <= rate * 14400:
        raise ValueError("Use a full 44.1 kHz generated performance.")
    return raw


def items(raw, key):
    rows = raw["notes"].get(key, [])
    if not isinstance(rows, list) or len(rows) > 120000:
        raise ValueError("This arrangement has an invalid part.")
    length = raw["frames"] / 44100
    for i, rec in enumerate(rows):
        if not isinstance(rec, list) or len(rec) < 4:
            raise ValueError("An instrument event is incomplete.")
        a, b = float(rec[0]), float(rec[1])
        p, v = int(rec[2]), int(rec[3])
        if not (math.isfinite(a + b) and 0 <= p <= 127 and 0 <= v <= 127):
            raise ValueError(
                "Check the timing, pitch or velocity of the instrument events."
            )
        a, b = max(0.0, a), min(length, b)
        if b <= a or v == 0:
            continue
        if key == "drums" and p not in sm.KIT_POSITION:
            raise ValueError(
                f"Unmapped drum sound {p}. Open the MIDI arrangement for this kit."
            )
        yield f"{key}:{i}", [a, b, p, v]


def read(source, session):
    from sheet_read import new_score

    source, session = Path(source), Path(session)
    data = new_score(source)
    raw = source_data(source)
    duration = raw["frames"] / 44100
    bpm = float(raw.get("bpm") or 120)
    if not 15 <= bpm <= 420:
        raise ValueError("The band tempo is out of range.")
    title, meter, key, minor = metadata(session)
    measure = meter[0] * Q * 4 // meter[1]
    times, count = clocks(session, duration, bpm, measure)
    data.update(
        title=title,
        part_name="Band",
        band=True,
        creator="Scorework",
        times=times,
        bpm=bpm,
        minor=minor,
        duration=duration,
    )
    clefs = []
    for staff, (k, label, clef, program, trans) in enumerate(PARTS):
        pitches = [e[2] for _, e in items(raw, k)]
        if k in ("other", "piano") and pitches and statistics.median(pitches) < 56:
            clef = "F4"
        clefs.append(clef)
        data["staffs"].append(
            dict(
                name=label,
                part=k,
                program=program,
                transpose=trans,
                kit=k == "drums",
                voice=staff + 1,
            )
        )
    data["bars"] = [
        dict(
            at=i * measure,
            dur=measure,
            meter=meter,
            key=key,
            number=str(i + 1),
            clefs=clefs,
        )
        for i in range(count)
    ]
    filled = set()
    # Chords snap together. Keep separate attacks when two hits of one
    # pitch round to the same grid position.
    for staff, info in enumerate(data["staffs"]):
        k = info["part"]
        for uid, (a, b, p, v) in items(raw, k):
            if info["kit"]:
                step, alter = sm.KIT_POSITION[p], 0
            else:
                step, alter = sm.spelling(p - info["transpose"], key)
            ideal = sm.ticks(data, a)
            last = count * measure
            slot = min(sm.nearest(ideal, TIME_GRID), last - TIME_GRID)
            if (staff, p, slot) in filled:
                nearby = [
                    j
                    for j in range(
                        max(0, slot - TIME_GRID),
                        min(last, slot + TIME_GRID * 2),
                        Q // 16,
                    )
                    if (staff, p, j) not in filled
                ]
                if not nearby:
                    raise ValueError(
                        "Too many overlapping repeats to display this part."
                    )
                slot = min(nearby, key=lambda j: abs(j - ideal))
            filled.add((staff, p, slot))
            tail = round(sm.interpolate(times["audio"], b, True))
            dur = max(TIME_GRID, sm.nearest(tail - ideal, TIME_GRID))
            if info["kit"]:
                dur = min(dur, Q // 2)
            dur = min(dur, last - slot)
            n = sm.make_note(
                uid, slot, dur, step, alter, staff, info["voice"], velocity=v
            )
            data["notes"].append(n)
    data["notes"].sort(key=sm.note_order)
    # A key may still be ringing at the next attack. Show a fresh note
    # there instead of tying the earlier note across its own retrigger.
    # The unquantized event still drives the actual band and stays intact.
    next_on = {}
    for note in reversed(data["notes"]):
        pitch_id = note["staff"], sm.sounding(data, note)
        if pitch_id in next_on:
            note["dur"] = min(note["dur"], next_on[pitch_id] - note["at"])
        next_on[pitch_id] = note["at"]
    if not data["notes"]:
        raise ValueError("This arrangement has no instrument events.")
    return sm.validate(data)


def vocals(session, source):
    """Offer only complete vocal pairs made against this very arrangement."""
    import word_edits as we

    session = Path(session)
    base = Path(source).parent
    if base.parent != session:
        return
    for name in we.all_edits(session):
        try:
            path = we.by_name(session, name)
            meta = json.loads(path.with_suffix(".json").read_text())
            if (
                meta.get("base") == base.name
                and not meta.get("original_recording", True)
                and all(
                    (path.with_suffix("") / p).is_file()
                    for p in ("Singing.flac", "Backing.flac")
                )
            ):
                yield name
        except (ValueError, OSError, AttributeError, TypeError):
            continue


def tied(score):
    """Return one audible event per chain and guard against malformed drafts."""
    notes = {n["id"]: n for n in score["notes"]}
    links = dict(score["ties"])
    ends = set(links.values())
    if (
        len(links) != len(score["ties"])
        or len(ends) != len(links)
        or any(
            not sm.is_tie(notes[k], notes[v]) or not notes[k]["dur"]
            for k, v in links.items()
        )
    ):
        raise ValueError("Tie adjacent notes of the same pitch on one staff.")
    for uid, n in notes.items():
        if uid in ends:
            continue
        if uid not in links:
            yield n
            continue
        tail = uid
        while tail in links:
            tail = links[tail]
        yield dict(n, dur=notes[tail]["at"] + notes[tail]["dur"] - n["at"])


def local_velocity(events, at):
    nearby = [v for a, b, p, v in events if abs(a - at) <= 6]
    if not nearby:
        nearby = [v for a, b, p, v in events]
    return int(statistics.median(nearby)) if nearby else 78


def project(base, edited, raw):
    """Resolve only changed events, retaining exact untouched event values."""
    sm.validate(edited)
    if not base.get("band") or any(
        edited.get(k) != base.get(k)
        for k in ("hash", "source", "staffs", "bars", "times", "duration", "ppq")
    ):
        raise ValueError("The band or beat map has changed. Reopen the sheet.")
    limit = base["duration"]
    by_part = {k: dict(items(raw, k)) for k in NAMES}
    orig = {
        uid: (k, event)
        for k, events in by_part.items()
        for uid, event in events.items()
    }
    old = {n["id"]: n for n in base["notes"]}
    if set(orig) != set(old):
        raise ValueError("The written notes no longer match the band.")
    current = {n["id"]: n for n in tied(edited)}
    changed = []
    for uid in sorted(old.keys() | current.keys()):
        n = current.get(uid)
        h = old.get(uid)
        before = None
        if h:
            k0, event = orig[uid]
            before = [k0, *event]
        if n is None:
            changed.append(dict(id=uid, before=before, after=[]))
            continue
        k = base["staffs"][n["staff"]]["part"]
        p = sm.sounding(base, n)
        marks = set(n.get("marks", [])) & SOUND_MARKS
        if (
            h
            and k0 == k
            and p == event[2]
            and n["at"] == h["at"]
            and n["dur"] == h["dur"]
            and not marks
        ):
            continue
        a = sm.seconds(base, n["at"])
        duration = sm.seconds(base, n["at"] + n["dur"]) - a
        if h:
            off = event[0] - sm.seconds(base, h["at"])
            a = (
                event[0]
                if n["at"] == h["at"]
                else max(0, a + sm.limit(off, -0.040, 0.040))
            )
            if n["dur"] == h["dur"] and "tenuto" not in marks:
                duration = event[1] - event[0]
        if a >= limit or min(duration, limit - a) < 0.012:
            raise ValueError(
                "Move the note inside the recorded song before comparing the band."
            )
        vel = event[3] if h and k == k0 else local_velocity(by_part[k].values(), a)
        vel = min(
            127,
            vel + (28 if "strong-accent" in marks else 17 if "accent" in marks else 0),
        )
        length = duration * (
            0.35 if "staccatissimo" in marks else 0.55 if "staccato" in marks else 1.0
        )
        end = min(limit, a + length)
        if h and n["at"] == h["at"] and n["dur"] == h["dur"] and not marks:
            end = event[1]
        after = [[k, a, end, p, vel]]
        if "trill-mark" in marks and end - a > 0.13:
            other = p
            if k != "drums":
                nxt = n["step"] + 1
                other = sm.limit(
                    sm.pitch(nxt, sm.key_alter(nxt, sm.bar_for(base, n["at"])["key"]))
                    + base["staffs"][n["staff"]].get("transpose", 0),
                    0,
                    127,
                )
            hits = sm.limit(round((end - a) / 0.085), 2, 128)
            after = [
                [
                    k,
                    a + (end - a) * j / hits,
                    a + (end - a) * (j + 1) / hits,
                    other if j % 2 else p,
                    vel,
                ]
                for j in range(hits)
            ]
        changed.append(dict(id=uid, before=before, after=after))
    changed.sort(key=lambda c: (c["before"] or c["after"][0])[1])
    return changed


def apply_events(raw, changes):
    """Preserve vocal guides and guitar techniques in the editable event list."""
    keep = {c["id"] for c in changes}
    new = collections.defaultdict(list)
    old_art = raw.get("articulations", [])
    art = {}
    for k in NAMES:
        for uid, rec in items(raw, k):
            if k == "guitar":
                i = int(uid.split(":")[1])
                if i < len(old_art):
                    art[uid] = old_art[i]
            if uid not in keep:
                new[k].append((rec, art.get(uid)))
    for c in changes:
        for k, *event in c["after"]:
            detail = art.get(c["id"]) if k == "guitar" else None
            if detail and detail.get("bend") and c.get("before"):
                # Bend points are absolute seconds in the performance.
                # When a note moves or changes length, keep them on the note.
                _, a, b, *_ = c["before"]
                start, end = event[:2]
                curve = [
                    [start + (float(t) - a) * (end - start) / max(1e-8, b - a), v]
                    for t, v in detail["bend"]
                    if a <= float(t) <= b
                ]
                detail = dict(detail, bend=curve if len(c["after"]) == 1 else [])
            new[k].append((event, detail))
    notes = dict(raw["notes"])
    for k in NAMES:
        new[k].sort(key=lambda pair: pair[0][0])
        notes[k] = [rec for rec, detail in new[k]]
    guitar = [detail or dict(kind="rhythm", bend=[]) for rec, detail in new["guitar"]]
    return dict(raw, notes=notes, articulations=guitar)
