"""Layout and reversible score coordinates for the interactive staff view.

The horizontal mapping gives short intervals, words and grace groups a
minimum amount of room. Its inverse is used for both snapping and seeking.
"""

from __future__ import annotations

import bisect
import collections
from dataclasses import dataclass

import sheet_model as sm

GAP = 10.0
HALF = GAP / 2
PAD = 24.0
LEDGERS = 9


@dataclass
class Spot:
    index: int
    tick: int
    staff: int
    step: int
    x: float
    y: float


@dataclass
class Measure:
    index: int
    row: int
    x: float
    right: float
    columns: list
    signature: bool
    bottom: list
    lines: list

    def point(self, at):
        return sm.interpolate(self.columns, at)

    def time(self, x):
        return sm.interpolate(self.columns, x, True)

    def height(self, staff, step):
        return self.lines[staff] + GAP * 4 - (step - self.bottom[staff]) * HALF


@dataclass
class Head:
    note: dict
    bar: int
    x: float
    y: float
    pos: int
    accidental: int | None
    slot: int
    scale: float = 1.0


@dataclass
class System:
    start: int
    end: int
    top: float
    bottom: float
    lines: list
    clef_x: float
    header: float

    @property
    def staffs(self):
        return tuple(i for i, line in enumerate(self.lines) if line is not None)


class Layout:
    def __init__(self, model, width, view=None):
        self.model = model
        self.data = d = view.drawing(model.data) if view else model.data
        self.width = self.requested_width = max(414, float(width))
        self.staffs = view.staffs if view else tuple(range(len(d["staffs"])))
        self.view = view
        self.split = bool(view and view.lower is not None)
        self.drawn = (*self.staffs, len(d["staffs"]) - 1) if self.split else self.staffs
        notes = d["notes"] if view else model.notes.values()
        self.visible = {n["id"] for n in notes}
        self.linked = {
            model.notes[uid]["staff"] for pair in d["slurs"] for uid in pair
            if uid in self.visible
        }
        self.rows = []
        self.measures = []
        self.heads = collections.defaultdict(list)
        self.by_id = collections.defaultdict(list)
        self.music = collections.defaultdict(list)
        self.marks = collections.defaultdict(list)
        self.has_lyrics = any(n.get("lyric") for n in notes)
        self.incoming = {v for u, v in d["ties"]}
        for i, n in sm.segments(d, notes):
            self.music[i].append(n)
        for group in self.music.values():
            group.sort(key=sm.note_order)
        for mark in d["marks"]:
            if mark["staff"] not in self.staffs:
                continue
            self.marks[sm.bar_index(d, mark["at"])].append(mark)
            if mark["kind"] == "lyric":
                self.has_lyrics = True
        bars = d["bars"]
        widths = []
        left = PAD + (38 if d.get("band") else 32 if self.has_lyrics else 2)
        for i, b in enumerate(bars):
            changed = i > 0 and b["meter"] != bars[i - 1]["meter"]
            self.prepare_heads(i, b)
            cols = self.widths(i, b)
            widths.append((cols, cols[-1][1] + (30 if changed else 0) + 32, changed))
            if d.get("band"):
                # Keep the densest bar legible even in a narrow pane or
                # at high zoom. The scroll area handles a single wide bar.
                header = left + 35 + abs(b["key"]) * 10 + (0 if i else 26)
                self.width = max(self.width, header + PAD + widths[-1][1] * 0.9)
        y = 68.0
        first = 0
        while first < len(bars):
            key = bars[first]["key"]
            begin = left + 35 + abs(key) * 10 + (26 if not first else 0)
            available = self.width - PAD - begin
            last = first
            total = 0.0
            while last < len(bars) and last - first < 5:
                b = bars[last]
                if b["key"] != key or any(b["clefs"][s] != bars[first]["clefs"][s] for s in self.drawn):
                    break
                extra = widths[last][1]
                if last > first and (
                    total + extra > available * (1 if d.get("band") else 1.04)
                    or any(m["kind"] == "section" for m in self.marks[last])
                ):
                    break
                total += extra
                last += 1
            lines, finish = self.spacing(first, last, y)
            row = System(first, last, y, finish, lines, left, begin)
            self.rows.append(row)
            x = begin
            for i in range(first, last):
                bar = bars[i]
                cols, w, change = widths[i]
                right = x + w * available / total
                start = x + min(18, (right - x) * 0.2) + (29 if change else 0)
                final = right - min(10, (right - x) * 0.08)
                anchor = [
                    (t, start + (final - start) * r / cols[-1][1]) for t, r in cols
                ]
                bottom = [sm.bottom_step(c) for c in bar["clefs"]]
                self.measures.append(
                    Measure(
                        i, len(self.rows) - 1, x, right, anchor, change, bottom, lines
                    )
                )
                self.place(i)
                x = right
            first = last
            y = finish
        self.height = max(180, y + 26.0)

    def instrument(self, staff):
        """Both printed keyboard staves edit the same performance part."""
        return self.staffs[0] if self.split else staff

    def drawn_staff(self, note):
        if self.split and note["step"] < 35:
            return self.drawn[-1]
        return note["staff"]

    def prepare_heads(self, i, bar):
        """Stagger seconds and stack accidentals before calculating column widths."""
        sm.printed_accidentals(
            self.music[i], bar["key"], self.incoming, bar.get("key_changes", ())
        )
        chords = collections.defaultdict(list)
        for n in self.music[i]:
            chords[n["at"], n["staff"], n.get("grace", 0)].append(n)
        for (_, staff, _), chord in chords.items():
            occupied = []
            slots = []
            for n in sorted(chord, key=lambda a: a["step"]):
                step = n["step"]
                column = next((k for k, last in enumerate(occupied) if step - last > 1),
                              len(occupied))
                if column == len(occupied):
                    occupied.append(step)
                else:
                    occupied[column] = step
                n["_shift"] = column * (12 if self.data.get("band") else 10)
                if self.data["staffs"][staff].get("kit"):
                    n.pop("printed_alter", None)
                if "printed_alter" in n:
                    slot = next((k for k, last in enumerate(slots) if step - last >= 5),
                                len(slots))
                    if slot == len(slots):
                        slots.append(step)
                    else:
                        slots[slot] = step
                    n["_slot"] = slot

    def widths(self, i, bar):
        begin = bar["at"]
        end = begin + bar["dur"]
        by_time = collections.defaultdict(list)
        for n in self.music[i]:
            by_time[n["at"]].append(n)
        captions = {
            m["at"]: m["text"] for m in self.marks[i] if m["kind"] == "lyric"
        }
        times = {begin, end, *by_time, *captions}
        if self.data.get("band"):
            # A rest is its own symbol. Interpolation between a short note
            # and the next attack can otherwise place it inside the flag.
            until = {}
            for n in self.music[i]:
                staff = n["staff"]
                at = until.get(staff, begin)
                if n["dur"] and at < n["at"]:
                    times.update(t for t, _ in sm.rest_spans(at, n["at"]))
                until[staff] = max(at, n["at"] + n["dur"])
            for at in until.values():
                times.update(t for t, _ in sm.rest_spans(at, end))
        times.update(
            m["at"]
            for m in self.marks[i]
            if m["kind"] == "chord" and begin <= m["at"] < end
        )
        positions = sorted(times)
        # Use the same coordinates on all staves. A quarter normally gets
        # 32 logical px, a sixteenth at least 18, and an empty bar less.
        density = 31 if by_time else 24
        packed = [(begin, 0.0)]
        for a, b in zip(positions, positions[1:]):
            this = by_time[a]
            following = by_time[b]
            width = max(17.0, density * ((b - a) / sm.PPQ) ** 0.78)
            if this or a in captions:
                label = max([len(n.get("lyric", "")) for n in this] + [len(captions.get(a, ""))])
                width = max(width, 7.2 * label + 8)
                if any(sm.duration_type(n["dur"])[1] for n in this):
                    width += 3
            if self.data.get("band"):
                # Reserve the actual extents of the surrounding chords.
                # Percussion positions never require accidentals.
                right = max((n["_shift"] + 9 + sm.duration_type(n["dur"])[1] * 5
                             for n in this), default=8)
                left = max((18 + 11 * n["_slot"] for n in following if "_slot" in n),
                           default=8)
                width = max(width, 23, right + left + 5)
            if following:
                count = max([-n.get("grace", 0) for n in following] + [0])
                width += count * 10
                if not self.data.get("band") and any("_slot" in n for n in following):
                    width += 7
            packed.append((b, packed[-1][1] + width))
        # Reserve space before a measure's downbeat for grace pickups.
        offset = max([-n.get("grace", 0) for n in by_time[begin]] + [0]) * 10
        offset += max((5 + 11 * n["_slot"] for n in by_time[begin] if "_slot" in n), default=0)
        return [(t, x + offset) for t, x in packed]

    def spacing(self, first, last, y):
        # Retain original staff indices for hit testing, drag and transposition.
        lines = [None] * len(self.data["staffs"])
        top = y + 9
        staffs = self.drawn
        if self.view and not self.split and self.view.simplified and len(staffs) > 1:
            active = {n["staff"] for i in range(first, last)
                      for group in (self.music[i], self.marks[i]) for n in group}
            staffs = tuple(s for s in staffs if s in active or s in self.linked) or staffs
        for staff in staffs:
            loft = 34 if staff == staffs[0] else 20
            below = 21
            words = False
            for i in range(first, last):
                bar = self.data["bars"][i]
                bottom = sm.bottom_step(bar["clefs"][staff])
                low, high = 0, 8
                for n in self.music[i]:
                    if n["staff"] != staff:
                        continue
                    low, high = min(low, n["step"] - bottom), max(high, n["step"] - bottom)
                    above = (n["step"] - bottom) * HALF
                    loft = max(loft, above - 40 + 20)
                    below = max(below, -above + 18)
                    words = words or bool(n.get("lyric"))
                for m in self.marks[i]:
                    if m["staff"] == staff and m["kind"] == "chord":
                        loft = max(loft, 43)
                    if m["staff"] == staff and m["kind"] == "lyric":
                        words = True
                if self.data.get("band") and any(n["staff"] == staff for n in self.music[i]):
                    # Beams and opposing stems can project past either
                    # extreme of a wide chord, including the last drum line.
                    loft = max(loft, (high - 8) * HALF + 33)
                    below = max(below, -low * HALF + 33)
            if words:
                below = max(below + 14, 43)
            line = top + loft
            lines[staff] = line
            top = line + 4 * GAP + below
        return lines, top + 9.0

    def place(self, i):
        m = self.measures[i]
        for n in self.music[i]:
            staff, step, grace = n["staff"], n["step"], n.get("grace", 0)
            x = m.point(n["at"]) + n["_shift"] + grace * 10
            head = Head(n, i, x, m.height(staff, step), step - m.bottom[staff],
                        n.get("printed_alter"), n.get("_slot", 0), 0.66 if grace else 1.0)
            self.heads[i].append(head)
            self.by_id[n["id"]].append(head)

    def row_at(self, y):
        return min(
            len(self.rows) - 1,
            bisect.bisect_right(self.rows, y, key=lambda row: row.bottom),
        )

    def part_at(self, x, y):
        """Only the margin label is clickable. Leave clefs and notes alone."""
        if self.view is None:
            return None
        row = self.rows[self.row_at(y)]
        if 0 <= x < row.clef_x - 2:
            for staff in row.staffs:
                if abs(y - row.lines[staff] - 2 * GAP) <= 1.65 * GAP:
                    return row.start, staff
        return None

    def number_box(self, index):
        measure = self.measures[index]
        row = self.rows[measure.row]
        left = row.clef_x - 4 if index == row.start else measure.x + 3
        width = 112 if self.view and self.view.expanded == index else 32
        return left, row.top + 3, min(width, measure.right - left), 15

    def number_at(self, x, y, *, detail_only=True):
        """Only the simplified band view can expand a bar. Any printed number can start practice."""
        if detail_only and (self.view is None or not self.view.simplified):
            return None
        row = self.rows[self.row_at(y)]
        if row.top <= y <= row.top + 21:
            end = row.end if self.data.get("band") else row.start + 1
            for i in range(row.start, end):
                left, _, width, _ = self.number_box(i)
                if left - 3 <= x < left + width:
                    return i
        return None

    def measure_at(self, x, y, clamp=False):
        row = self.rows[self.row_at(y)]
        if not clamp and (
            x < row.header - 5
            or x > self.width - PAD + 3
            or y < self.rows[0].top
            or y > self.rows[-1].bottom
        ):
            return
        i = bisect.bisect_right(
            self.measures, x, row.start, row.end, key=lambda m: m.right
        )
        return self.measures[min(row.end - 1, i)]

    def locate(self, x, y, grid, clamp=False, staff=None):
        m = self.measure_at(x, y, clamp)
        if not m:
            return
        b = self.data["bars"][m.index]
        ticks = b["at"]
        if staff not in self.drawn or m.lines[staff] is None:
            staff = min(self.rows[m.row].staffs, key=lambda i: abs(y - m.lines[i] - 20))
        step = m.bottom[staff] + sm.limit(
            round((m.lines[staff] + 4 * GAP - y) / HALF), -LEDGERS, 8 + LEDGERS
        )
        if self.data["staffs"][staff].get("kit"):
            step = sm.limit(step, min(sm.KIT), max(sm.KIT))
        max_grid = (b["dur"] - 1) // grid * grid
        at = ticks + sm.limit(sm.nearest(m.time(x) - ticks, grid), 0, max_grid)
        return Spot(m.index, at, staff, step, m.point(at), m.height(staff, step))

    def hit(self, x, y):
        row = self.rows[self.row_at(y)]
        winner = None
        distance = 1.0
        for i in range(row.start, row.end):
            for h in self.heads.get(i, ()):
                dx = (x - h.x) / (9 * h.scale + 1.0)
                dy = (y - h.y) / (6 * h.scale + 1.6)
                d = dx * dx + dy * dy
                if d <= distance:
                    distance = d
                    winner = h
        return winner

    def group(self, left, top, right, bottom):
        return {
            h.note["id"]
            for i in range(
                self.rows[self.row_at(top)].start, self.rows[self.row_at(bottom)].end
            )
            for h in self.heads.get(i, ())
            if left <= h.x <= right and top <= h.y <= bottom
        }

    def anchor(self, tick):
        m = self.measures[sm.bar_index(self.data, tick)]
        return m, m.point(tick)
