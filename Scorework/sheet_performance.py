"""Apply sheet edits to the recorded timing of a single-instrument MIDI take.

Match the unedited score once. This keeps the pianist's key velocities, note
releases, pedal and tempo events in place outside the explicitly changed notes.
"""

from bisect import bisect_left, bisect_right
from collections import defaultdict
from dataclasses import dataclass
from statistics import median
import mido
import sheet_model as sm


@dataclass(frozen=True)
class Played:
    track: int
    start: int
    stop: int
    attack: int
    release: int
    on: object
    off: object


class PlayerClock:
    def __init__(self, midi):
        self.steps = [(0, 0.0, 0.5 / midi.ticks_per_beat)]
        t = 0
        for e in mido.merge_tracks(midi.tracks):
            t += e.time
            if e.type == "set_tempo":
                if e.tempo <= 0:
                    raise ValueError("Check the performance tempo.")
                self.steps.append(
                    (t, self.seconds(t), e.tempo / 1e6 / midi.ticks_per_beat)
                )

    def seconds(self, tick):
        a, b, rate = self.steps[
            bisect_right(self.steps, tick, key=lambda row: row[0]) - 1
        ]
        return b + (tick - a) * rate

    def ticks(self, sec):
        sec = max(0.0, sec)
        a, b, rate = self.steps[
            bisect_right(self.steps, sec, key=lambda row: row[1]) - 1
        ]
        return a + round((sec - b) / rate)


def notes(midi):
    """Retain the track and event numbers, including velocity-zero releases."""
    if midi.type == 2 or midi.ticks_per_beat <= 0:
        raise ValueError("This performance has no shared beat clock.")
    result = []
    for track_id, track in enumerate(midi.tracks):
        active = {}
        t = 0
        for i, msg in enumerate(track):
            t += msg.time
            if msg.type not in ("note_off", "note_on"):
                continue
            key = msg.channel, msg.note
            if msg.type == "note_on" and msg.velocity:
                if key in active:
                    raise ValueError("Repeated attacks overlap in the performance.")
                active[key] = (i, t, msg)
            elif key in active:
                j, start, on = active.pop(key)
                if start >= t:
                    raise ValueError("There is an empty note in the performance.")
                result.append(Played(track_id, start, t, j, i, on, msg))
            else:
                raise ValueError("The performance has a missing note attack.")
        if active:
            raise ValueError("The performance has a missing key release.")
    if (
        not result
        or len({(n.track, n.on.channel) for n in result}) != 1
        or result[0].on.channel == 9
    ):
        raise ValueError("Choose a single piano performance for this comparison.")
    return sorted(result, key=lambda n: n.start)


def sounding(data):
    """One event for each attack. Ties continue the key already held."""
    tied = dict(data["ties"])
    skip = set(tied.values())
    notes = {n["id"]: n for n in data["notes"]}
    items = {}
    for n in sorted(notes.values(), key=sm.note_order):
        uid = n["id"]
        if uid in skip:
            continue
        start = n["at"]
        dur = n["dur"]
        last = uid
        while last in tied:
            last = tied[last]
            dur += notes[last]["dur"]
        if not dur:
            dur = 78
            start = max(0, start + dur * n.get("grace", -1))
        items[uid] = dict(
            at=start,
            dur=dur,
            pitch=sm.pitch(n["step"], n["alter"]),
            marks=sorted(n.get("marks", [])),
        )
    return items


def pair(group, events, clock):
    """A monotone one-to-one assignment per pitch, allowing extra attacks in a take."""
    times = [clock.seconds(n.start) for n in events]
    # Prefix maxima over earlier played notes. Score notes cannot consume
    # a performance event twice, even if they occur very close together.
    best = [(0.0, None)] * (len(times) + 1)

    def prefix(i):
        value, path = 0.0, None
        while i:
            if best[i][0] > value:
                value, path = best[i]
            i -= i & -i
        return value, path

    for at, uid in sorted(group):
        updates = []
        for i in range(bisect_left(times, at - 0.205), bisect_right(times, at + 0.205)):
            value, path = prefix(i)
            reward = 1.0 - 0.71 * abs(times[i] - at) / 0.205
            updates.append((i + 1, value + reward, (uid, events[i], path)))
        for j, value, path in updates:
            while j < len(best):
                if best[j][0] < value:
                    best[j] = (value, path)
                j += j & -j
    _, trail = prefix(len(times))
    while trail:
        uid, n, trail = trail
        yield uid, n


def match(base, score, performance, clock):
    keyed = defaultdict(list)
    actual = defaultdict(list)
    for uid, q in score.items():
        keyed[q["pitch"]].append((sm.seconds(base, q["at"]), uid))
    for n in performance:
        actual[n.on.note].append(n)
    return {
        k: v
        for pitch, group in keyed.items()
        for k, v in pair(group, actual[pitch], clock)
    }


def articulation(marks):
    if "staccatissimo" in marks:
        return 0.34
    if "staccato" in marks:
        return 0.51
    if "tenuto" in marks:
        return 1.0
    return 0.94


def expression(marks):
    if "strong-accent" in marks:
        return 24
    return 17 if "accent" in marks else 0


def project(base, edited, midi):
    """Make a new file from changed attacks. Never overwrite the take on disk."""
    if edited["hash"] != base["hash"] or edited["bars"] != base["bars"]:
        raise ValueError("This score no longer matches the original measures.")
    clock = PlayerClock(midi)
    played = notes(midi)
    old = sounding(base)
    new = sounding(edited)
    match_by_id = match(base, old, played, clock)
    changes = sorted([k for k in old.keys() | new.keys() if old.get(k) != new.get(k)])

    def error(q, why):
        bar = sm.bar_for(base, q["at"])["number"]
        raise ValueError(
            f"Bar {bar} · {why} Use Current sheet to play the written notes."
        )

    updates = []
    removed = set()
    earliest = None
    for uid in changes:
        prior = old.get(uid)
        now = new.get(uid)
        before = match_by_id.get(uid)
        if prior and not before:
            error(prior, "No close key press for the edited note.")
        if before:
            removed.update(
                [(before.track, before.attack), (before.track, before.release)]
            )
            first = clock.seconds(before.start)
            earliest = first if earliest is None else min(earliest, first)
        if not now:
            continue
        start = sm.seconds(base, now["at"])
        duration = sm.seconds(base, now["at"] + now["dur"]) - start
        marks = now["marks"]
        if before:
            # Keep fine timing for a pitch or accent change. For a move,
            # carry only a small deviation from the local beat.
            old_start = sm.seconds(base, prior["at"])
            deviation = sm.limit(first - old_start, -0.020, 0.020)
            at = (
                before.start
                if prior["at"] == now["at"]
                else clock.ticks(start + deviation)
            )
            strength = (
                before.on.velocity + expression(marks) - expression(prior["marks"])
            )
            if prior["dur"] == now["dur"] and articulation(marks) == articulation(
                prior["marks"]
            ):
                end = at + (before.stop - before.start)
            else:
                end = clock.ticks(clock.seconds(at) + duration * articulation(marks))
        else:
            at = clock.ticks(start)
            end = clock.ticks(start + duration * articulation(marks))
            neighbours = sorted(played, key=lambda n: abs(n.start - at))[:7]
            strength = round(median(n.on.velocity for n in neighbours)) + expression(
                marks
            )
        earliest = (
            clock.seconds(at) if earliest is None else min(earliest, clock.seconds(at))
        )

        def add(a, b, p):
            updates.append([a, max(a + 1, b), p, sm.limit(strength, 1, 127), uid])

        if "trill-mark" in marks and (not prior or "trill-mark" not in prior["marks"]):
            step = next(n["step"] for n in edited["notes"] if n["id"] == uid) + 1
            high = sm.pitch(
                step, sm.key_alter(step, sm.bar_for(base, now["at"])["key"])
            )
            stride = max(1, round(midi.ticks_per_beat / 8))
            for i, t in enumerate(range(at, max(at + 1, end), stride)):
                add(
                    t,
                    min(end, t + stride),
                    now["pitch"] if i % 2 == 0 else min(127, high),
                )
        else:
            add(at, end, now["pitch"])
    if not changes:
        return dict(
            matched=len(match_by_id),
            written=len(old),
            changed=0,
            first=0.0,
            bars=[],
            clamped=0,
        )
    # A new note may release early to clear an existing attack. Never cut
    # an unedited key press to make room for an overlapping replacement.
    keys = defaultdict(list)
    for p in played:
        if (p.track, p.attack) not in removed:
            keys[p.on.note].append([p.start, p.stop, p.on.note, 0, None])
    for row in updates:
        keys[row[2]].append(row)
    clamped = 0
    for group in keys.values():
        group.sort(key=lambda e: e[0])
        for a, b in zip(group, group[1:]):
            if a[1] <= b[0]:
                continue
            if a[4] and b[0] > a[0]:
                a[1] = b[0]
                clamped += 1
            elif (
                b[4]
                and a[1] < b[1]
                and a[0] < b[0]
                and clock.seconds(a[1]) - clock.seconds(b[0]) < 0.022
            ):
                b[0] = a[1]
                clamped += 1
            else:
                error(new[a[4] or b[4]], "That piano key is already held.")
    track = played[0].track
    channel = played[0].on.channel
    events = []
    tick = 0
    for pos, msg in enumerate(midi.tracks[track]):
        tick += msg.time
        if msg.type == "end_of_track" or (track, pos) in removed:
            continue
        events.append((tick, 1, pos, msg))
    for at, end, pitch, strength, uid in updates:
        events.append(
            (
                at,
                2,
                0,
                mido.Message("note_on", channel=channel, note=pitch, velocity=strength),
            )
        )
        events.append(
            (
                end,
                0,
                0,
                mido.Message("note_on", channel=channel, note=pitch, velocity=0),
            )
        )
    events.append(
        (
            max(tick, max((r[1] for r in updates), default=0)),
            3,
            0,
            mido.MetaMessage("end_of_track"),
        )
    )
    last = 0
    output = mido.MidiTrack()
    for t, _, _, msg in sorted(events, key=lambda e: e[:3]):
        output.append(msg.copy(time=t - last))
        last = t
    midi.tracks[track] = output
    return dict(
        matched=len(match_by_id),
        written=len(old),
        changed=len(changes),
        first=earliest,
        bars=sm.changed_bars(base, edited),
        clamped=clamped,
    )


def render(base, edited, performance, folder):
    import engine

    midi = mido.MidiFile(performance)
    report = project(base, edited, midi)
    target = folder / "Edited performance.mid"
    midi.save(target)
    engine.synth(target, folder / "Edited performance.flac")
    sm.atomic(folder / "Performance changes.json", report)
    return report
