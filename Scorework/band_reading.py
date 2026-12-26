"""Reversible reading views of a generated band arrangement.

Work in original staff and event IDs throughout editing. Never pass a filtered
list to the draft, mixer or performance renderer, where omission means Delete.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from statistics import median

import sheet_model as sm

Q = sm.PPQ
ALL, MAIN, ESSENTIALS = range(3)
DETAIL_NAMES = {ALL: "All notes", MAIN: "Main notes", ESSENTIALS: "Essentials"}


def beat_span(bar):
    top, bottom = bar["meter"]
    unit = Q * 4 // bottom
    return 3 * unit if bottom >= 8 and top >= 6 and top % 3 == 0 else min(Q, unit)


def automatic_beams(notes, bar, reserved):
    """Join consecutive short attacks within one beat, never across rests.

    Choose one representative per chord. An explicit beam, a split note or
    competing durations at the same onset take precedence over a guess.
    """
    beat = beat_span(bar)
    attacks = defaultdict(list)
    for n in notes:
        attacks[n["staff"], n["voice"], n["at"]].append(n)
    group = []
    end = key = None
    for (staff, voice, at), chord in sorted(attacks.items()):
        n = min(chord, key=sm.note_order)
        next_key = staff, voice, (at - bar["at"]) // beat
        span = n["dur"]
        allowed = (
            0 < span < Q and (at - bar["at"]) % beat + span <= beat
            and all(a["dur"] == span and a["id"] not in reserved
                    and not a.get("inward") and not a.get("outward") for a in chord)
        )
        if not allowed or at != end or key != next_key:
            if len(group) > 1:
                yield group
            group = []
        if allowed:
            group.append(n)
        end, key = at + span, next_key
    if len(group) > 1:
        yield group


def _level(note):
    return note.get("velocity", 80)


def _secondary(data):
    """Find quiet details in busy passages using each part's local dynamics."""
    groups = defaultdict(list)
    for n in data["notes"]:
        groups[n["staff"], sm.bar_index(data, n["at"])].append(n)
    for (staff, i), notes in groups.items():
        bar = data["bars"][i]
        part = data["staffs"][staff]
        if part["part"] == "bass" or len(notes) < max(5, 2 * bar["dur"] / Q):
            continue
        attacks = defaultdict(list)
        for n in notes:
            attacks[n["at"]].append(n)
        typical = median(max(map(_level, group)) for group in attacks.values())
        times = sorted(attacks)
        for j, at in enumerate(times):
            chord = attacks[at]
            weak_beat = (at - bar["at"]) % (Q // 2) != 0
            if part.get("kit"):
                # Keep the kick, snare, tom fills and accent cymbals. Reduce
                # soft subdivisions of a busy hi-hat pattern only.
                for n in chord:
                    if (sm.sounding(data, n) in (42, 44, 46)
                            and (weak_beat or len(chord) > 1)
                            and _level(n) < 0.78 * typical and len(times) > 2 * bar["dur"] / Q):
                        yield n
                continue
            # Keep exposed melody notes and strong chords. A soft, short
            # pitch inside another note's sustain is often a partial.
            lead = max(chord, key=lambda a: (_level(a), a["dur"], a["step"]))
            for n in chord:
                if n["dur"] >= Q or n.get("grace"):
                    continue
                if n is not lead:
                    competes = n["dur"] != lead["dur"] or abs(n["step"] - lead["step"]) <= 1
                    if _level(n) < _level(lead) * (0.79 if competes else 0.58):
                        yield n
                elif (weak_beat and j and j + 1 < len(times) and n["dur"] <= Q // 4
                      and _level(n) < 0.66 * typical and times[j + 1] - times[j - 1] <= Q
                      and any(a["at"] + a["dur"] > at for a in attacks[times[j - 1]])):
                    yield n


def _essentials(data, secondary):
    """Choose one line per pitched part without moving an attack.

    Compute choices from the original events once. An edit in one measure
    must not cause another measure to be reinterpreted.
    """
    attacks = defaultdict(list)
    for n in data["notes"]:
        if n["id"] not in secondary and not n.get("grace"):
            attacks[n["staff"], n["at"]].append(n)
    hidden = set(secondary)
    repeats = {}
    previous = None
    for (staff, at), chord in sorted(attacks.items()):
        info = data["staffs"][staff]
        if info.get("kit"):
            # Keep the kick, snare, fills, crashes and the pulse of an
            # exposed hi-hat. Skip a supporting hat under a stronger hit.
            hats = [n for n in chord if sm.sounding(data, n) in (42, 44, 46)]
            if hats and len(hats) < len(chord):
                peak = max(map(_level, chord))
                hidden.update(n["id"] for n in hats if _level(n) < peak * 0.85)
            continue
        if (previous and (previous["staff"] != staff
                          or previous["at"] + previous["dur"] + Q < at)):
            previous = None

        def prominence(n):
            # Favour a clear upper line among equally loud chord tones,
            # while avoiding octave jumps to a short, stray overtone.
            jump = abs(n["step"] - previous["step"]) if previous else 0
            sustain = min(n["dur"] / Q, 1)
            return _level(n) + 12 * sustain - min(16, 2 * max(0, jump - 3)), n["step"]

        lead = max(chord, key=prominence)
        hidden.update(n["id"] for n in chord if n is not lead)
        # Two unaccented, identical sixteenths on an eighth-note grid
        # can share one written pulse. Keep both original IDs for editing.
        if (previous and len(chord) == 1 and previous["dur"] == lead["dur"] == Q // 4
                and previous["at"] + Q // 4 == at
                and previous["at"] >= sm.bar_for(data, at)["at"]
                and (previous["at"] - sm.bar_for(data, at)["at"]) % (Q // 2) == 0
                and previous["step"] == lead["step"] and previous["alter"] == lead["alter"]
                and _level(lead) <= 1.1 * _level(previous)):
            repeats[previous["id"]] = lead["id"]
        previous = lead
    return hidden, repeats


def keyboard_bars(data):
    """Choose one clef per keyboard passage without touching the actual take."""
    bars = [dict(bar, clefs=list(bar["clefs"])) for bar in data["bars"]]
    for staff, info in enumerate(data["staffs"]):
        if info.get("part") not in ("other", "piano"):
            continue
        chords = [defaultdict(list) for _ in bars]
        held = set()
        keys = (n for n in data["notes"] if n["staff"] == staff)
        for i, note in sm.segments(data, keys):
            chords[i][note["at"]].append(note["step"])
            if note["inward"] and note["at"] == bars[i]["at"]:
                held.add(i)
        if not any(chords):
            continue
        default = bars[0]["clefs"][staff]
        clefs = (default, "F4" if default == "G2" else "G2")
        bottoms = [sm.bottom_step(clef) for clef in clefs]

        # A chord shares its ledger lines. Count them only once. Long runs
        # of ledger lines are especially difficult to read. Strongly avoid
        # creating an extreme reach (seven or more) to save a few short ones.
        def weight(steps):
            lines = max(0, steps) // 2
            return lines + max(0, lines - 3) ** 2 + 120 * max(0, lines - 6)

        def burden(groups, bottom):
            return sum(weight(bottom - min(notes)) + weight(max(notes) - bottom - 8)
                       for notes in groups.values())

        # Find the best path through two choices per bar. A change costs
        # roughly two bars of eighth-note ledgers. Stay put through sustained
        # notes, silence and ties in the cost.
        prev = (0, 1)
        path = []
        for i, groups in enumerate(chords):
            change = 16 if groups and i not in held else float("inf")
            choice = [1 - c if prev[1 - c] + change < prev[c] else c for c in (0, 1)]
            prev = tuple(prev[j] + (change if c != j else 0) + burden(groups, bottoms[c])
                         for c, j in enumerate(choice))
            path.append(choice)
        c = int(prev[1] < prev[0])
        for bar, prior in zip(reversed(bars), reversed(path)):
            bar["clefs"][staff] = clefs[c]
            c = prior[c]
    return bars


def lower_notes(score, notes):
    """A two-staff keyboard reading. Keep linked phrases on the same staff."""
    by_id = {n["id"]: n for n in notes}
    adjacent = defaultdict(set)
    for name in ("beams", "ties", "slurs"):
        for group in score[name]:
            for a, b in zip(group, group[1:]):
                if a in by_id and b in by_id:
                    adjacent[a].add(b)
                    adjacent[b].add(a)
    seen, lower = set(), set()
    for uid in by_id:
        if uid in seen:
            continue
        group, pending = {uid}, [uid]
        while pending:
            for other in adjacent.get(pending.pop(), ()):
                if other not in group:
                    pending.append(other)
                    group.add(other)
        seen.update(group)
        if median(by_id[k]["step"] for k in group) < 35:  # middle C
            lower.update(group)
    return lower


@dataclass
class View:
    staffs: tuple
    notes: list
    detail: int
    omitted: int
    expanded: int | None = None
    bars: list | None = None
    lower: set | None = None

    def drawing(self, score):
        """Create notation-only staff indices. The real instrument is unchanged."""
        bars = self.bars or score["bars"]
        if self.lower is None:
            return dict(score, bars=bars, notes=self.notes)
        upper = self.staffs[0]
        extra = len(score["staffs"])
        lower = dict(score["staffs"][upper], name="Lower", voice=extra + 1)
        notes = [
            dict(n, staff=extra, voice=extra + 1) if n["id"] in self.lower else n
            for n in self.notes
        ]
        split = []
        for bar in bars:
            clefs = [*bar["clefs"], "F4"]
            clefs[upper] = "G2"
            split.append(dict(bar, clefs=clefs))
        return dict(score, bars=split, notes=notes, staffs=[*score["staffs"], lower])

    @property
    def simplified(self):
        return self.detail != ALL

    def notation(self, score):
        """A separate, compact engraving for PDF and MusicXML only."""
        score = self.drawing(score)
        staffs = self.staffs if self.lower is None else (*self.staffs, len(score["staffs"]) - 1)
        selected = {i: k for k, i in enumerate(staffs)}
        ids = {n["id"] for n in score["notes"]}
        links = {
            key: [group for group in score[key] if ids.issuperset(group)]
            for key in ("ties", "slurs", "beams")
        }
        parts = [score["staffs"][i] for i in staffs]
        suffix = " + ".join(score["staffs"][i]["name"] for i in self.staffs) if len(parts) <= 3 else "Band"
        if self.lower is not None:
            score = dict(score, band=False, band_part=True, part_name=parts[0]["name"])
            suffix += " · Two staves"
        if self.simplified:
            suffix += " · " + DETAIL_NAMES[self.detail]
        if self.expanded is not None:
            suffix += f" · Bar {score['bars'][self.expanded]['number']} in full"
        return sm.validate(dict(
            score, title=score["title"] + " · " + suffix, staffs=parts,
            bars=[dict(b, clefs=[b["clefs"][i] for i in staffs]) for b in score["bars"]],
            notes=[dict(n, staff=selected[n["staff"]]) for n in score["notes"]],
            marks=[dict(m, staff=selected[m["staff"]]) for m in score["marks"]
                   if m["staff"] in selected], **links,
        ))


class Reading:
    def __init__(self, base):
        self.bars = keyboard_bars(base)
        self.original = {n["id"]: n for n in base["notes"]}
        self.secondary = {n["id"] for n in _secondary(base)}
        self.outline = None

    def view(self, score, detail=MAIN, part=None, *, expanded=None, split=False):
        """Editing a note, adding text or connecting notes always protects them.

        Derive the reduction from the immutable take, so deleting one visible
        note cannot reshuffle unrelated measures or hide another user edit.
        """
        parts = score["staffs"]
        if detail not in DETAIL_NAMES:
            raise ValueError("Choose how much detail to show.")
        if part is None:
            choices = {p["part"] for p in parts}
        elif isinstance(part, str):
            choices = {part}
        else:
            choices = set(part)
        indices = tuple(i for i, p in enumerate(parts) if p["part"] in choices)
        if not indices or len(indices) != len(choices):
            raise ValueError("Choose a band instrument from this arrangement.")
        simple = detail != ALL
        start = stop = -1
        if not simple:
            expanded = None
        if expanded is not None:
            if type(expanded) is not int or not 0 <= expanded < len(score["bars"]):
                raise ValueError("Choose a bar in this arrangement.")
            bar = score["bars"][expanded]
            start, stop = bar["at"], bar["at"] + bar["dur"]
        protected = {uid for k in ("beams", "slurs", "ties") for group in score[k] for uid in group}
        # Include notes that enter on a tie. Protect the whole event so
        # the previous measure still has the start of that sustain.
        eligible = {
            n["id"] for n in score["notes"]
            if simple and not (n["at"] < stop and n["at"] + max(1, n["dur"]) > start)
            and not n.get("marks") and not n.get("lyric")
            and n["id"] not in protected and n == self.original.get(n["id"])
        }
        hidden = self.secondary if simple else set()
        joined = {}
        if detail == ESSENTIALS:
            if self.outline is None:
                self.outline = _essentials(
                    dict(score, notes=self.original.values()), self.secondary
                )
            hidden, pairs = self.outline
            joined = {a: b for a, b in pairs.items() if a in eligible and b in eligible}
            hidden = hidden.union(joined.values())
        selected, omitted = [], 0
        hits = defaultdict(list)
        for n in score["notes"]:
            staff, uid = n["staff"], n["id"]
            if staff not in indices:
                continue
            if simple and parts[staff].get("kit"):
                hits[staff, n["at"]].append(n)
            if uid in hidden and uid in eligible:
                omitted += 1
                continue
            if uid in joined:
                n = dict(n, dur=Q // 2)
            selected.append(n)
        if simple and part is None:
            active = {n["staff"] for n in selected} | {m["staff"] for m in score["marks"]}
            indices = tuple(i for i in indices if i in active) or indices

        # A generated drum sample is 90 ms long regardless of the groove.
        # Write even eighths as eighths, instead of a sixteenth and a rest
        # after every strike. Keep exact attacks, stops at beats and manual
        # durations. The original duration still drives playback and editing.
        if hits or detail == ESSENTIALS:
            future = {}
            for j in range(len(selected) - 1, -1, -1):
                n = selected[j]
                staff, at, uid = n["staff"], n["at"], n["id"]
                if not parts[staff].get("kit"):
                    if detail == ESSENTIALS:
                        # The chosen line follows the next attack instead
                        # of drawing ties through a new melody note.
                        end = future.get(staff)
                        if uid in eligible and end is not None and at < end < at + n["dur"]:
                            selected[j] = dict(n, dur=end - at)
                        future[staff] = at
                    continue
                bar = sm.bar_for(score, at)
                beat = beat_span(bar)
                limit = min(bar["at"] + bar["dur"], at + beat - (at - bar["at"]) % beat)
                if (staff, at) not in future:
                    future[staff, at] = min(limit, future.get(staff, limit)) - at
                    future[staff] = at
                gap = future[staff, at]
                if (gap >= Q // 2 and n["dur"] == Q // 4
                        and all(a["id"] in eligible for a in hits[staff, at])):
                    selected[j] = dict(n, dur=Q if gap >= Q else Q // 2)
        lower = lower_notes(score, selected) if split and part in ("other", "piano") else None
        return View(indices, selected, detail, omitted, expanded, self.bars, lower)
