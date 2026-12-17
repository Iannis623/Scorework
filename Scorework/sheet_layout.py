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


class Layout:
    def __init__(self, model, width):
        self.model = model
        self.data = d = model.data
        self.width = max(414, float(width))
        self.rows = []
        self.measures = []
        self.heads = collections.defaultdict(list)
        self.by_id = collections.defaultdict(list)
        self.music = collections.defaultdict(list)
        self.marks = collections.defaultdict(list)
        self.has_lyrics = any(n.get("lyric") for n in model.notes.values())
        self.incoming = {v for u, v in d["ties"]}
        for i, n in sm.segments(d, model.notes.values()):
            self.music[i].append(n)
        for group in self.music.values():
            group.sort(key=sm.note_order)
        for mark in d["marks"]:
            self.marks[sm.bar_index(d, mark["at"])].append(mark)
        bars = d["bars"]
        widths = []
        for i, b in enumerate(bars):
            changed = i > 0 and b["meter"] != bars[i - 1]["meter"]
            cols = self.widths(i, b)
            widths.append((cols, cols[-1][1] + (30 if changed else 0) + 32, changed))
        y = 68.0
        first = 0
        while first < len(bars):
            key = bars[first]["key"]
            left = PAD + (38 if d.get("band") else 32 if self.has_lyrics else 2)
            begin = left + 35 + abs(key) * 10 + (26 if not first else 0)
            available = self.width - PAD - begin
            last = first
            total = 0.0
            while last < len(bars) and last - first < 5:
                b = bars[last]
                if b["key"] != key or b["clefs"] != bars[first]["clefs"]:
                    break
                extra = widths[last][1]
                if last > first and (
                    total + extra > available * 1.04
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

    def widths(self, i, bar):
        begin = bar["at"]
        end = begin + bar["dur"]
        by_time = collections.defaultdict(list)
        for n in self.music[i]:
            by_time[n["at"]].append(n)
        times = {begin, end, *by_time}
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
            if this:
                label = max([len(n.get("lyric", "")) for n in this] + [0])
                width = max(width, 6.6 * label + 8)
                if any(sm.duration_type(n["dur"])[1] for n in this):
                    width += 3
            if following:
                count = max([-n.get("grace", 0) for n in following] + [0])
                width += count * 10
                if any(
                    n["alter"] != sm.key_alter(n["step"], bar["key"]) for n in following
                ):
                    width += 7
            packed.append((b, packed[-1][1] + width))
        # Reserve space before a measure's downbeat for grace pickups.
        offset = max([-n.get("grace", 0) for n in by_time[begin]] + [0]) * 10
        if by_time[begin] and any(
            n["alter"] != sm.key_alter(n["step"], bar["key"]) for n in by_time[begin]
        ):
            offset += 5
        return [(t, x + offset) for t, x in packed]

    def spacing(self, first, last, y):
        lines = []
        top = y + 9
        for staff, info in enumerate(self.data["staffs"]):
            loft = 34 if staff == 0 else 20
            below = 21
            words = False
            for i in range(first, last):
                bar = self.data["bars"][i]
                bottom = sm.bottom_step(bar["clefs"][staff])
                for n in self.music[i]:
                    if n["staff"] != staff:
                        continue
                    above = (n["step"] - bottom) * HALF
                    loft = max(loft, above - 40 + 20)
                    below = max(below, -above + 18)
                    words = words or bool(n.get("lyric"))
                for m in self.marks[i]:
                    if m["staff"] == staff and m["kind"] == "chord":
                        loft = max(loft, 43)
            if words:
                below = max(below + 14, 43)
            line = top + loft
            lines.append(line)
            top = line + 4 * GAP + below
        return lines, top + 9.0

    def place(self, i):
        m = self.measures[i]
        bar = self.data["bars"][i]
        sm.printed_accidentals(self.music[i], bar["key"], self.incoming)
        chords = collections.defaultdict(list)
        for n in self.music[i]:
            chords[n["at"], n["staff"], n.get("grace", 0)].append(n)
        for (t, staff, grace), group in chords.items():
            previous = -1000
            moved = False
            prev_alter = -1000
            slot = 0
            for n in sorted(group, key=lambda n: n["step"]):
                step = n["step"]
                pos = step - m.bottom[staff]
                moved = pos - previous <= 1 and not moved
                x = m.point(t) + (10 if moved else 0) + grace * 10
                previous = pos
                y = m.height(staff, step)
                acc = n.get("printed_alter")
                if acc is not None:
                    slot = 0 if pos - prev_alter >= 5 else (slot + 1) % 3
                    prev_alter = pos
                head = Head(n, i, x, y, pos, acc, slot, 0.66 if grace else 1.0)
                self.heads[i].append(head)
                self.by_id[n["id"]].append(head)

    def row_at(self, y):
        return min(
            len(self.rows) - 1,
            bisect.bisect_right(self.rows, y, key=lambda row: row.bottom),
        )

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
        if staff is None:
            staff = min(range(len(m.lines)), key=lambda i: abs(y - m.lines[i] - 20))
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
            for h in self.heads[i]:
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
            for h in self.heads[i]
            if left <= h.x <= right and top <= h.y <= bottom
        }

    def anchor(self, tick):
        m = self.measures[sm.bar_index(self.data, tick)]
        return m, m.point(tick)
