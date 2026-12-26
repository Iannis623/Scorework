"""Notation data shared by the canvas and the offline export worker.

Times are integer ticks measured from the beginning of the written score.
Notes have stable identities. All pitch edits keep the notated spelling.
No audio, rendering or GUI libraries are needed to open an edit.
"""

from __future__ import annotations

import bisect
import copy
import contextlib
from platform_support import lock_file
import hashlib
import json
import math
import os
import tempfile
from pathlib import Path

PPQ = 960
LENGTHS = {
    "Whole": 3840,
    "Half": 1920,
    "Quarter": 960,
    "Eighth": 480,
    "16th": 240,
    "32nd": 120,
    "64th": 60,
}
GRIDS = {
    "1/4": 960,
    "1/8": 480,
    "1/16": 240,
    "1/32": 120,
    "1/64": 60,
    "1/8 triplet": 320,
    "1/16 triplet": 160,
}
ARTICULATIONS = (
    "staccato",
    "accent",
    "tenuto",
    "strong-accent",
    "staccatissimo",
    "trill-mark",
    "fermata",
)
STEPS = "CDEFGAB"
SEMITONES = (0, 2, 4, 5, 7, 9, 11)
ACCIDENTALS = {-2: "𝄫", -1: "♭", 0: "", 1: "♯", 2: "𝄪"}
FORMAT = "scorework.sheet.1"


def limit(value, low, high):
    return min(max(value, low), high)


def nearest(tick, span):
    return math.floor(tick / span + 0.5) * span


def key_alter(step, key):
    letters = "FCGDAEB" if key >= 0 else "BEADGCF"
    return (1 if key > 0 else -1) if STEPS[step % 7] in letters[: abs(key)] else 0


def pitch(step, alter=0):
    return 12 * (step // 7) + SEMITONES[step % 7] + alter


def spelling(midi, key):
    # Prefer diatonic pitches in the current key, then single accidentals.
    choices = []
    for step in range((midi // 12) * 7 - 1, (midi // 12) * 7 + 8):
        alter = midi - pitch(step)
        if abs(alter) > 1:
            continue
        preference = (
            0
            if alter == key_alter(step, key)
            else 1
            if alter == 0
            else 2
            if (alter > 0) == (key >= 0)
            else 3
        )
        choices.append((preference, step, alter))
    return min(choices)[1:]


# Positions on the five percussion lines. Drum parts always use channel
# ten. The displayed step carries a kit sound, not a sounding frequency.
KIT = {
    33: (35, "Low kick"),
    34: (44, "Pedal hat"),
    35: (37, "Side stick"),
    36: (36, "Kick"),
    37: (41, "Low floor tom"),
    38: (43, "High floor tom"),
    39: (45, "Low tom"),
    40: (40, "Electric snare"),
    41: (38, "Snare"),
    42: (47, "Low mid tom"),
    43: (48, "High mid tom"),
    44: (50, "High tom"),
    45: (51, "Ride"),
    46: (42, "Closed hi-hat"),
    47: (46, "Open hi-hat"),
    48: (49, "Crash"),
    49: (55, "Splash"),
}
KIT_POSITION = {value: step for step, (value, name) in KIT.items()}


def channel(data, index):
    return 9 if data["staffs"][index].get("kit") else index


def sounding(data, n):
    definition = data["staffs"][n["staff"]]
    if definition.get("kit"):
        return KIT[n["step"]][0]
    return pitch(n["step"], n["alter"]) + definition.get("transpose", 0)


def note_name(n, data=None):
    if data is not None and data["staffs"][n["staff"]].get("kit"):
        return KIT[limit(n["step"], min(KIT), max(KIT))][1]
    return (
        STEPS[n["step"] % 7] + ACCIDENTALS.get(n["alter"], "") + str(n["step"] // 7 - 1)
    )


def length_name(d):
    if not d:
        return "Grace note"
    for name, val in LENGTHS.items():
        if d == val:
            return name
        if d * 2 == val * 3:
            return "Dotted " + name.lower()
        if d * 3 == val * 2:
            return name + " triplet"
    return f"{d / PPQ:.3g} quarter beats"


def duration_type(d):
    if d <= 0:
        return 480, 0, False
    for v in LENGTHS.values():
        for dots, num, den in ((0, 1, 1), (1, 3, 2), (2, 7, 4)):
            if d * den == num * v:
                return v, dots, False
        if d * 3 == 2 * v:
            return v, 0, True
    return min(LENGTHS.values(), key=lambda x: abs(x - d)), 0, False


def make_note(uid, at, dur, step, alter, staff, voice=1, **extra):
    return dict(
        id=str(uid),
        at=int(at),
        dur=int(dur),
        step=int(step),
        alter=int(alter),
        staff=int(staff),
        voice=int(voice),
        **extra,
    )


def note_order(n):
    return n["at"], n["staff"], n.get("grace", 0), n["voice"], n["step"], n["id"]


def end_time(score):
    bar = score["bars"][-1]
    return bar["at"] + bar["dur"]


def bar_index(score, at):
    return max(0, bisect.bisect_right(score["bars"], at, key=lambda bar: bar["at"]) - 1)


def bar_for(score, at):
    return score["bars"][bar_index(score, at)]


def key_at(score, at):
    """Find the active key, including a change partway through a measure."""
    bar = bar_for(score, at)
    for change in reversed(bar.get("key_changes", ())):
        if change["at"] <= at:
            return change["key"]
    return bar["key"]


def interpolate(points, value, reverse=False):
    a, b = (1, 0) if reverse else (0, 1)
    i = limit(
        bisect.bisect_right(points, value, key=lambda item: item[a]), 1, len(points) - 1
    )
    x, y = points[i - 1 : i + 1]
    return x[b] + (value - x[a]) * (y[b] - x[b]) / max(y[a] - x[a], 1.0e-9)


def seconds(score, at, clock="audio"):
    return max(0.0, interpolate(score["times"].get(clock, score["times"]["audio"]), at))


def ticks(score, sec, clock="audio"):
    return limit(
        round(
            interpolate(score["times"].get(clock, score["times"]["audio"]), sec, True)
        ),
        0,
        end_time(score) - 1,
    )


def fingerprint(source):
    return hashlib.sha256(Path(source).read_bytes()).hexdigest()


def origin(doc):
    if not doc:
        return
    if Path(doc).name == "Arrangement.json" and Path(doc).is_file():
        return Path(doc)
    for ext in (".musicxml", ".abc"):
        path = Path(doc).with_suffix(ext)
        if path.is_file():
            return path


def directory(session, source):
    session, source = Path(session), Path(source)
    label = source.stem
    if session != source.parent and source.parent.name != "Generated":
        label += " · " + source.parent.name
    return session / "Score edits" / label


def band_source(session, source):
    if not session or not source:
        return False
    source = Path(source)
    if source.name != "Arrangement.json" or source.parent.parent != Path(session):
        return False
    import stem_audio

    return source.is_file() and source.parent == stem_audio.generated(Path(session))


def has_performance(session, source):
    """Only piano sessions pair the notation with a played MIDI take."""
    return bool(
        session
        and source
        and Path(source) == Path(session) / "Piano.musicxml"
        and (Path(session) / "Performance.mid").is_file()
    )


def edit_file(session, source, sha):
    return directory(session, source) / ("Draft " + sha[:12] + ".json")


def draft_data(base, draft=None):
    """Keep the original score and current take's clock separate from edits."""
    data = copy.deepcopy(base)
    if draft is not None:
        if not isinstance(draft, dict) or draft.get("format", FORMAT) != FORMAT:
            raise ValueError("Choose a compatible Scorework sheet draft.")
        if draft["hash"] != base["hash"]:
            raise ValueError("This draft belongs to another score.")
        for key in ("notes", "ties", "slurs", "beams"):
            if not isinstance(draft[key], list):
                raise ValueError("Invalid notes or connections in the draft.")
            data[key] = draft[key]
        for n in data["notes"]:
            if (not isinstance(n.get("id"), str) or not isinstance(n.get("lyric", ""), str)
                    or not all(isinstance(n.get(k), int)
                               for k in ("staff", "voice", "step", "alter", "at", "dur"))
                    or not all(isinstance(mark, str) for mark in n.get("marks", []))):
                raise ValueError("Invalid note in the draft.")
        # A sung word may have a timestamp but no corresponding vocal note.
        for mark in draft.get("marks", []):
            if mark["kind"] != "lyric":
                continue
            if (not isinstance(mark["text"], str) or not isinstance(mark["at"], int)
                    or not isinstance(mark["staff"], int) or not 0 <= mark["staff"] < len(data["staffs"])
                    or not 0 <= mark["at"] < end_time(data)):
                raise ValueError("Invalid lyric cue in the draft.")
            data["marks"].append(mark)
    return data


@contextlib.contextmanager
def locked(folder):
    """Keep simultaneous editor windows from winning the same name."""
    folder.mkdir(parents=True, exist_ok=True)
    with (folder / ".scorework.lock").open("a") as lock:
        lock_file(lock, wait=True)
        yield


def revision(score):
    # Include the time maps. An unchanged page can be paired with a new take.
    raw = json.dumps(score, sort_keys=True, allow_nan=False, separators=(",", ":"))
    return hashlib.sha256(raw.encode()).hexdigest()


def saved_preview(folder, score):
    audio = folder / "Listen.flac"
    try:
        info = json.loads((folder / "Listen.json").read_text())
        stat = audio.stat()
        if info["file"] == [stat.st_size, stat.st_mtime_ns] and info[
            "score"
        ] == revision(score):
            return audio
    except (OSError, ValueError, TypeError, KeyError):
        pass


def changed_bars(base, score):
    """Include both ends of a move, deleted notes and edited connections."""
    earlier = {n["id"]: n for n in base["notes"]}
    later = {n["id"]: n for n in score["notes"]}
    changed = {
        k for k in earlier.keys() | later.keys() if earlier.get(k) != later.get(k)
    }
    for kind in ("ties", "beams", "slurs"):
        for chain in set(map(tuple, base[kind])) ^ set(map(tuple, score[kind])):
            changed.update(chain)
    bars = {
        bar_index(score, notes[k]["at"])
        for k in changed
        for notes in (earlier, later)
        if k in notes
    }

    def cues(data):
        return {
            (m["at"], m["staff"], m["text"])
            for m in data.get("marks", ()) if m["kind"] == "lyric"
        }

    bars.update(bar_index(score, t) for t, _, _ in cues(base) ^ cues(score))
    return sorted(bars)


def atomic(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(
        mode="w", encoding="utf-8", dir=path.parent, delete=False, prefix=".sheet-"
    ) as f:
        try:
            json.dump(
                value, f, ensure_ascii=False, separators=(",", ":"), allow_nan=False
            )
            f.flush()
            os.fsync(f.fileno())
            f.close()
            os.replace(f.name, path)
        finally:
            Path(f.name).unlink(missing_ok=True)


def keep_unreadable(folder, raw):
    """Keep the original bytes intact before the user edits a recovered sheet."""
    with tempfile.NamedTemporaryFile(
        dir=folder, prefix="Unreadable draft ", suffix=".json", delete=False
    ) as backup:
        backup.write(raw)
        backup.flush()
        os.fsync(backup.fileno())
    return Path(backup.name)


def validate(score):
    if score.get("format") != FORMAT or score.get("ppq") != PPQ:
        raise ValueError("This score needs a different version of Scorework.")
    bars = score["bars"]
    t = 0
    if not bars or not 1 <= len(score["staffs"]) <= 8:
        raise ValueError("Missing measures or staff information.")
    for b in bars:
        if b["at"] != t or b["dur"] <= 0 or len(b["clefs"]) != len(score["staffs"]):
            raise ValueError("Invalid measures in this score.")
        t += b["dur"]
    for clock in ("audio", "score"):
        times = score["times"][clock]
        if len(times) < 2 or any(
            not (a < c and b < d and math.isfinite(d))
            for (a, b), (c, d) in zip(times, times[1:])
        ):
            raise ValueError("The score tempo map is invalid.")
    ids = set()
    for n in score["notes"]:
        if n["id"] in ids or not (
            0 <= n["at"] < t
            and 0 <= n["dur"] <= t - n["at"]
            and 0 <= n["staff"] < len(score["staffs"])
            and 0 <= pitch(n["step"], n["alter"]) <= 127
            and abs(n["alter"]) <= 2
        ):
            raise ValueError("A note is outside the score or has an invalid pitch.")
        if score["staffs"][n["staff"]].get("kit") and (
            n["step"] not in KIT or n["alter"]
        ):
            raise ValueError("Select an available percussion sound.")
        if not 0 <= sounding(score, n) <= 127:
            raise ValueError("A sounding note is outside the MIDI range.")
        ids.add(n["id"])
    for kind in ("ties", "slurs", "beams"):
        if any(len(g) < 2 or any(i not in ids for i in g) for g in score[kind]):
            raise ValueError("A note connection has an unknown endpoint.")
    return score


def is_tie(a, b):
    return (
        a["staff"] == b["staff"]
        and a["at"] + a["dur"] == b["at"]
        and a["dur"] > 0
        and b["dur"] > 0
        and (a["step"], a["alter"]) == (b["step"], b["alter"])
    )


def is_beam(a, b, score):
    return (
        a["staff"] == b["staff"]
        and 0 < a["dur"] < PPQ
        and 0 < b["dur"] < PPQ
        and a["at"] + a["dur"] == b["at"]
        and bar_index(score, a["at"]) == bar_index(score, b["at"])
    )


class Score:
    """Small reversible edits. History stores the affected notes, not the audio."""

    def __init__(self, data):
        self.data = validate(data)
        self.notes = {n["id"]: n for n in data["notes"]}
        self.history = []
        self.future = []
        self.sequence = 1
        self.selection = set()
        self.version = 0

    def snapshot(self):
        return {**self.data, "notes": sorted(self.notes.values(), key=note_order)}

    def events(self, ids=None):
        return sorted(
            (
                self.notes[i]
                for i in (ids if ids is not None else self.selection)
                if i in self.notes
            ),
            key=note_order,
        )

    def changes(self):
        return {k: self.data[k] for k in ("ties", "slurs", "beams", "marks")}

    def commit(self, label, updates, connections=None, select=None):
        prior = {k: self.notes.get(k) for k in updates}
        links = self.changes()
        updated = {**links, **(connections or {})}
        present = lambda i: updates.get(i, self.notes.get(i))
        if updates:
            updated["ties"] = [
                x
                for x in updated["ties"]
                if all(map(present, x)) and is_tie(*map(present, x))
            ]
            updated["slurs"] = [
                x
                for x in updated["slurs"]
                if all(map(present, x)) and present(x[0])["at"] < present(x[-1])["at"]
            ]
            updated["beams"] = [
                x
                for x in updated["beams"]
                if all(map(present, x))
                and all(
                    is_beam(present(a), present(b), self.data) for a, b in zip(x, x[1:])
                )
            ]
        if updates == prior and updated == links:
            return False
        new = set(self.selection if select is None else select)
        self.history.append(
            (label, (prior, links, self.selection.copy()), (updates, updated, new))
        )
        del self.history[:-160]
        self.future.clear()
        self.apply(self.history[-1][2])
        return True

    def apply(self, target):
        patch, links, selection = target
        for uid, n in patch.items():
            if n is None:
                self.notes.pop(uid, None)
            else:
                self.notes[uid] = n
        self.data.update(links)
        self.selection = selection.intersection(self.notes)
        self.version += 1

    def undo(self):
        if self.history:
            record = self.history.pop()
            self.future.append(record)
            self.apply(record[1])
            return record[0]

    def redo(self):
        if self.future:
            record = self.future.pop()
            self.history.append(record)
            self.apply(record[2])
            return record[0]

    def add(self, at, dur, step, staff, alter=None):
        at = limit(int(at), 0, end_time(self.data) - 1)
        dur = limit(int(dur), 1, end_time(self.data) - at)
        info = self.data["staffs"][staff]
        if info.get("kit"):
            step, alter = limit(step, min(KIT), max(KIT)), 0
        elif alter is None:
            alter = key_alter(step, key_at(self.data, at))
        if (
            not 0 <= pitch(step, alter) <= 127
            or not 0 <= pitch(step, alter) + info.get("transpose", 0) <= 127
        ):
            raise ValueError("This pitch is outside the MIDI range.")
        for n in self.notes.values():
            if (
                n["staff"] == staff
                and n["at"] == at
                and pitch(n["step"], n["alter"]) == pitch(step, alter)
                and n["dur"]
            ):
                self.selection = {n["id"]}
                return False
        while "u" + str(self.sequence) in self.notes:
            self.sequence += 1
        uid = "u" + str(self.sequence)
        voice = self.data["staffs"][staff].get("voice", 1)
        n = make_note(uid, at, dur, step, alter, staff, voice)
        return self.commit("Add note", {uid: n}, select={uid})

    def remove(self, ids=None):
        affected = set(ids if ids is not None else self.selection).intersection(
            self.notes
        )
        return self.commit(
            "Delete notes",
            {i: None for i in affected},
            select=self.selection - affected,
        )

    def duplicates(self, patch):
        before = set()
        for uid, n in self.notes.items():
            if uid not in patch and n["dur"]:
                before.add((n["at"], pitch(n["step"], n["alter"]), n["staff"]))
        for n in patch.values():
            if (
                n["dur"]
                and (n["at"], pitch(n["step"], n["alter"]), n["staff"]) in before
            ):
                return True
            before.add((n["at"], pitch(n["step"], n["alter"]), n["staff"]))
        return False

    def moved(self, dt, dstep, staff=None):
        group = self.events()
        if not group:
            return {}
        kit = [
            n["step"]
            for n in group
            if self.data["staffs"][
                staff if staff is not None and len(group) == 1 else n["staff"]
            ].get("kit")
        ]
        if kit:
            dstep = limit(dstep, min(KIT) - min(kit), max(KIT) - max(kit))
        shift = limit(
            int(dt),
            -min(n["at"] for n in group),
            end_time(self.data) - max(n["at"] + max(1, n["dur"]) for n in group),
        )
        patch = {}
        for n in group:
            at = n["at"] + shift
            step = n["step"] + dstep
            alter = n["alter"]
            if dstep and alter == key_alter(n["step"], key_at(self.data, n["at"])):
                alter = key_alter(step, key_at(self.data, at))
            if not 0 <= pitch(step, alter) <= 127:
                return {}
            dest = n["staff"] if staff is None or len(group) > 1 else staff
            definition = self.data["staffs"][dest]
            if definition.get("kit"):
                alter = 0
            elif not 0 <= pitch(step, alter) + definition.get("transpose", 0) <= 127:
                return {}
            voice = (
                n["voice"]
                if dest == n["staff"]
                else self.data["staffs"][dest].get("voice", 1)
            )
            patch[n["id"]] = {
                **n,
                "step": step,
                "alter": alter,
                "at": at,
                "staff": dest,
                "voice": voice,
            }
        return {} if self.duplicates(patch) else patch

    def transpose(self, semitones):
        patch = {}
        for n in self.events():
            if channel(self.data, n["staff"]) == 9:
                raise ValueError("Select pitched instruments to transpose.")
            value = pitch(n["step"], n["alter"]) + semitones
            if (
                not 0 <= value <= 127
                or not 0 <= sounding(self.data, n) + semitones <= 127
            ):
                raise ValueError("The selection would go outside the MIDI range.")
            step, alter = spelling(value, key_at(self.data, n["at"]))
            patch[n["id"]] = {**n, "step": step, "alter": alter}
        if self.duplicates(patch):
            raise ValueError("Another note already has this pitch and start time.")
        return self.commit("Transpose", patch)

    def drum(self, step):
        if step not in KIT or any(
            channel(self.data, n["staff"]) != 9 for n in self.events()
        ):
            raise ValueError("Choose drum notes and a kit sound.")
        patch = {n["id"]: dict(n, step=step, alter=0) for n in self.events()}
        if self.duplicates(patch):
            raise ValueError("That drum is already playing at this time.")
        return self.commit("Change drum sound", patch)

    def duration(self, value=None):
        patch = {}
        for n in self.events():
            if value is None:
                base, dots, _ = duration_type(n["dur"])
                dur = base if dots else 3 * base // 2
            else:
                dur = value
            changed = {**n, "dur": min(dur, end_time(self.data) - n["at"])}
            changed.pop("grace", None)
            patch[n["id"]] = changed
        return self.commit("Change duration", patch)

    def lyrics(self, values):
        edits = {}
        for uid, value in values.items():
            if uid not in self.notes:
                raise ValueError("This note has been removed.")
            cleaned = " ".join(value.strip().split())
            if len(cleaned) > 160 or not cleaned.isprintable():
                raise ValueError("Use a short word or syllable on each note.")
            update = self.notes[uid].copy()
            if cleaned:
                update["lyric"] = cleaned
            else:
                update.pop("lyric", None)
            edits[uid] = update
        return self.commit("Edit lyrics", edits, select=set(edits))

    def articulation(self, mark):
        remove = all(mark in n.get("marks", []) for n in self.events())
        patch = {}
        for n in self.events():
            marks = set(n.get("marks", []))
            if remove:
                marks.discard(mark)
            else:
                marks.add(mark)
            patch[n["id"]] = {**n, "marks": sorted(marks)}
        return self.commit("Change articulation", patch)

    def accidental(self, value):
        patch = {}
        for n in self.events():
            if channel(self.data, n["staff"]) == 9:
                raise ValueError("Choose a kit sound on the drum staff.")
            if (
                not 0 <= pitch(n["step"], value) <= 127
                or not 0 <= sounding(self.data, dict(n, alter=value)) <= 127
            ):
                raise ValueError(
                    "This accidental would put a note outside the MIDI range."
                )
            patch[n["id"]] = {**n, "alter": value}
        if self.duplicates(patch):
            raise ValueError("Another note already has this pitch and start time.")
        return self.commit("Change accidental", patch)

    def connect(self, kind):
        group = self.events()
        if len(group) < 2:
            raise ValueError("Select at least two notes.")
        groups = list(self.data[kind])
        if kind == "ties":
            chains = []
            for a in group:
                for b in group:
                    if is_tie(a, b):
                        chains.append([a["id"], b["id"]])
                        break
            if not chains:
                raise ValueError(
                    "A tie needs adjacent notes of the same pitch on one staff."
                )
            for pair in chains:
                if pair not in groups:
                    groups.append(pair)
        elif kind == "beams":
            heads = []
            for n in group:
                if not heads or n["at"] != heads[-1]["at"]:
                    heads.append(n)
            if (
                len(heads) < 2
                or len({n["staff"] for n in group}) > 1
                or not all(is_beam(a, b, self.data) for a, b in zip(heads, heads[1:]))
            ):
                raise ValueError(
                    "Beam consecutive eighth notes or shorter notes within one bar on the same staff."
                )
            groups = [g for g in groups if not set(g).intersection(self.selection)]
            groups.append([n["id"] for n in heads])
        elif kind == "slurs":
            if group[0]["at"] == group[-1]["at"]:
                raise ValueError("Select notes at different times for a slur.")
            pair = [group[0]["id"], group[-1]["id"]]
            if pair not in groups:
                groups.append(pair)
        return self.commit(
            {"ties": "Tie notes", "slurs": "Connect notes", "beams": "Beam notes"}[
                kind
            ],
            {},
            {kind: groups},
        )

    def disconnect(self):
        return self.commit(
            "Remove connections",
            {},
            {
                k: [g for g in self.data[k] if not self.selection.intersection(g)]
                for k in ("ties", "slurs", "beams")
            },
        )

    def reset(self, source, label="Restore original"):
        original = copy.deepcopy(source)
        patch = dict.fromkeys(self.notes)
        patch.update({n["id"]: n for n in original["notes"]})
        return self.commit(
            label, patch, {k: original[k] for k in self.changes()}, set()
        )


def segments(data, notes):
    """Split sustained notes at bar lines and key changes for engraving only."""
    stops = end_time(data)
    for n in notes:
        at = n["at"]
        end = at + n["dur"]
        while at < stops:
            index = bar_index(data, at)
            measure = data["bars"][index]
            finish = min(measure["at"] + measure["dur"], end)
            for change in measure.get("key_changes", ()):
                if at < change["at"] < finish:
                    finish = change["at"]
                    break
            spans = rest_spans(at, finish) if n["dur"] else [(at, 0)]
            for tick, duration in spans:
                piece = {
                    **n,
                    "at": tick,
                    "dur": duration,
                    "inward": tick != n["at"],
                    "outward": tick + duration != end,
                }
                if piece["inward"]:
                    for key in ("lyric", "marks"):
                        piece.pop(key, None)
                yield index, piece
            if finish >= end:
                break
            at = finish


def bottom_step(clef):
    # The G clef marks G4, the F clef F3, and the C clef C4.
    if clef == "P3":
        return 37
    return {"F": 31, "G": 39, "C": 35}.get(clef[0], 39) - 2 * (int(clef[1:]) - 1)


def rest_spans(start, end):
    options = [
        (d, dots, d * num // den)
        for d in LENGTHS.values()
        for dots, num, den in ((0, 1, 1), (1, 3, 2), (2, 7, 4))
        if not d * num % den
    ]
    options.extend((d, 0, d * 2 // 3) for d in LENGTHS.values())
    options = sorted(options, key=lambda e: e[-1], reverse=True)
    while start < end:
        remain = end - start
        length = next((d for _, _, d in options if d == remain), 0)
        if length == 0:
            length = next(
                (d for _, _, d in options if d < remain and d % 60 == 0), remain
            )
        yield start, length
        start += length


def printed_accidentals(group, key, incoming, changes=()):
    """Pitch alterations and printed accidentals are separate in MusicXML."""
    state = {}
    changes = iter(changes)
    change = next(changes, None)
    for n in sorted(group, key=note_order):
        while change and change["at"] <= n["at"]:
            key = change["key"]
            state.clear()
            change = next(changes, None)
        if n["inward"] or n["id"] in incoming:
            continue
        step = n["step"]
        k = n["staff"], step
        if n["alter"] != state.get(k, key_alter(step, key)):
            n["printed_alter"] = n["alter"]
        state[k] = n["alter"]
