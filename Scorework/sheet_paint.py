"""Engrave the editable score with the same local SMuFL font as Verovio."""

from __future__ import annotations

import base64
import collections
import io
import math
import re
import platform_support as host

from PyQt6.QtCore import QPointF, QRectF, Qt
from PyQt6.QtGui import (
    QColor,
    QFont,
    QFontDatabase,
    QPainter,
    QPainterPath,
    QPen,
    QRawFont,
)

import band_reading
import sheet_model as sm
from sheet_layout import GAP, HALF, PAD

INK = QColor("#222231")
RULE = QColor("#626678")
MUTED = QColor("#767989")
PURPLE = QColor("#663ac1")
HOVER = QColor("#225eac")
CURSOR = QColor("#0c9379")
PAPER = QColor("#fffefa")
CLEFS = {"G": 0xE050, "F": 0xE062, "C": 0xE05C, "P": 0xE069}
ACC = {-2: 0xE264, -1: 0xE260, 0: 0xE261, 1: 0xE262, 2: 0xE263}
REST = {
    3840: 0xE4E3,
    1920: 0xE4E4,
    960: 0xE4E5,
    480: 0xE4E6,
    240: 0xE4E7,
    120: 0xE4E8,
    60: 0xE4E9,
}
MARKS = {
    "staccato": 0xE4A2,
    "accent": 0xE4A0,
    "tenuto": 0xE4A4,
    "strong-accent": 0xE4AC,
    "staccatissimo": 0xE4A6,
    "trill-mark": 0xE566,
    "fermata": 0xE4C0,
}
CENTER = Qt.AlignmentFlag.AlignCenter
LEFT = Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
RIGHT = Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter


class Glyphs:
    """Load the subset already shipped with the installed notation engine."""

    family = None

    def __init__(self, home):
        if Glyphs.family is None:
            css = host.site_packages(home) / "verovio/data/Bravura.css"
            if not css.is_file():
                raise ValueError("The Verovio music font could not be found.")
            encoded = re.search(r"base64,([A-Za-z0-9+/=]+)", css.read_text())
            data = base64.b64decode(encoded[1])
            if host.WINDOWS and data.startswith(b"wOF2"):
                # DirectWrite and Qt's offscreen Windows plugin need the
                # TrueType container. Keep the decoded font in this process.
                from fontTools.ttLib.woff2 import decompress

                decoded = io.BytesIO()
                decompress(io.BytesIO(data), decoded)
                data = decoded.getvalue()
            handle = QFontDatabase.addApplicationFontFromData(data)
            names = QFontDatabase.applicationFontFamilies(handle)
            if not names:
                raise ValueError("Cannot load the Bravura music font.")
            Glyphs.family = names[0]
        font = QFont(Glyphs.family)
        font.setPixelSize(40)
        self.raw = QRawFont.fromFont(font)
        self.shapes = {}

    def shape(self, code):
        if code not in self.shapes:
            idx = self.raw.glyphIndexesForString(chr(code))[0]
            self.shapes[code] = self.raw.pathForGlyph(idx)
        return self.shapes[code]

    def draw(self, p, code, x, y, color=INK, scale=1.0, height=None):
        path = self.shape(code)
        box = path.boundingRect()
        p.save()
        p.translate(x, y)
        p.scale(scale, scale if height is None else height / max(0.001, box.height()))
        p.translate(-box.center().x(), 0)
        p.fillPath(path, color)
        p.restore()


def text(
    p,
    box,
    value,
    size=12,
    color=INK,
    align=LEFT,
    *,
    strong=False,
    serif=False,
    italic=False,
):
    font = QFont("DejaVu Serif" if serif else "IBM Plex Sans")
    font.setPixelSize(size)
    if strong:
        font.setWeight(QFont.Weight.DemiBold)
    font.setItalic(italic)
    p.setFont(font)
    p.setPen(color)
    p.drawText(
        QRectF(*box),
        align,
        p.fontMetrics().elidedText(
            str(value), Qt.TextElideMode.ElideRight, int(box[2])
        ),
    )


def line(p, x, y, x2, y2, pen=INK, width=1.0):
    p.setPen(QPen(pen, width))
    p.drawLine(QPointF(x, y), QPointF(x2, y2))


def curve(p, x0, y0, x1, y1, h, color, thickness):
    dx = x1 - x0
    if dx <= 2:
        return
    q = QPainterPath(QPointF(x0, y0))
    c0 = x0 + dx * 0.22
    c1 = x1 - dx * 0.22
    q.cubicTo(c0, y0 + h, c1, y1 + h, x1, y1)
    q.cubicTo(c1, y1 + h + thickness, c0, y0 + h + thickness, x0, y0)
    p.fillPath(q, color)


def ledger(p, x, y, position, color=INK, scale=1.0):
    if position < 0:
        steps = range(-2, position - 1, -2)
    elif position > 8:
        steps = range(10, position + 1, 2)
    else:
        return
    for step in steps:
        v = y + (position - step) * HALF
        line(p, x - 9 * scale, v, x + 9 * scale, v, color, 1.22 * scale)


def flags(note):
    base = sm.duration_type(note["dur"])[0]
    return max(0, round(math.log2(sm.PPQ / base)))


class Engraver:
    def __init__(self, layout, glyphs):
        self.l = layout
        self.d = layout.data
        self.glyphs = glyphs
        self.connections = collections.defaultdict(list)
        self.chords = {}
        self.directions = {}
        self.beams = collections.defaultdict(list)
        self.beamed = set()
        self.make_links()

    def make_links(self):
        for kind in ("ties", "slurs"):
            for a, b in self.d[kind]:
                if self.l.by_id[a] and self.l.by_id[b]:
                    self.join(self.l.by_id[a][-1], self.l.by_id[b][0], kind)
        for group in self.l.by_id.values():
            for a, b in zip(group, group[1:]):
                self.join(a, b, "ties")
        for i, heads in self.l.heads.items():
            groups = collections.defaultdict(list)
            attacks = collections.defaultdict(list)
            for h in heads:
                n = h.note
                groups[
                    (n["staff"], n["voice"], n["at"], n["dur"], n.get("grace", 0))
                ].append(h)
            for group in groups.values():
                group.sort(key=lambda h: h.y)
                n = group[0].note
                attacks[n["staff"], n["at"], n.get("grace", 0)].append(group)
                for head in group:
                    self.chords[head.note["id"], head.bar, head.note["at"]] = group
            if self.d.get("band"):
                # Let the upper and lower voice have independent stems
                # when a sustained tone and a short attack start together.
                for parts in attacks.values():
                    if len(parts) > 1:
                        parts.sort(key=lambda g: sum(h.y for h in g) / len(g))
                        for k, chord in enumerate(parts):
                            for head in chord:
                                self.directions[id(head)] = k < len(parts) / 2
        beams = list(self.d["beams"])
        if self.d.get("band"):
            reserved = {uid for group in beams for uid in group}
            for i, music in self.l.music.items():
                for group in band_reading.automatic_beams(music, self.d["bars"][i], reserved):
                    beams.append([n["id"] for n in group])
        for group in beams:
            if not self.l.visible.issuperset(group):
                continue
            heads = [self.l.by_id[k][0] for k in group]
            if (
                len(heads) < 2
                or heads[-1].bar != heads[0].bar
                or any(not flags(h.note) for h in heads)
            ):
                continue
            self.beams[heads[0].bar].append(heads)
            for h in heads:
                for other in self.chords[h.note["id"], h.bar, h.note["at"]]:
                    self.beamed.add((other.note["id"], h.bar, other.note["at"]))

    def join(self, a, b, kind):
        r = self.l.measures[a.bar].row
        s = self.l.measures[b.bar].row
        for k in range(r, s + 1):
            self.connections[k].append((a, b, kind, r, s))

    def meter(self, p, meter, x, y):
        for i, number in enumerate(meter):
            value = str(number)
            scale = 0.91 if len(value) == 1 else 0.73
            for j, digit in enumerate(value):
                self.glyphs.draw(
                    p,
                    0xE080 + int(digit),
                    x + 12 * (j - (len(value) - 1) * 0.5),
                    y + 10 + 20 * i,
                    scale=scale,
                )

    def title(self, p):
        w = self.l.width
        text(
            p,
            (PAD, 12, w - 2 * PAD - 145, 31),
            self.d["title"],
            20,
            INK,
            serif=True,
            strong=True,
        )
        text(
            p,
            (w - PAD - 148, 16, 148, 24),
            f"{self.d['bpm']:g} BPM   ·   {len(self.d['bars'])} bars",
            12,
            RULE,
            RIGHT,
            strong=True,
        )
        names = "   /   ".join(self.d["staffs"][i]["name"] for i in self.l.staffs)
        if self.l.view and self.l.view.simplified:
            names += "      ·      " + band_reading.DETAIL_NAMES[self.l.view.detail]
        text(p, (PAD, 40, w - 2 * PAD, 19), names, 12, MUTED)
        line(p, PAD, 65, w - PAD, 65, QColor("#e2e0e5"), 1.0)

    def header(self, p, row, label=None):
        bar = self.d["bars"][row.start]
        for staff in row.staffs:
            y = row.lines[staff]
            x = row.clef_x
            for gap in range(5):
                line(p, x, y + gap * GAP, self.l.width - PAD, y + gap * GAP, RULE, 0.88)
            clef = bar["clefs"][staff]
            kind = clef[0]
            self.glyphs.draw(
                p, CLEFS.get(kind, 0xE050), x + 17, y + GAP * (5 - int(clef[1:]))
            )
            if self.l.has_lyrics or self.d.get("band"):
                name = self.d["staffs"][staff]["name"]
                text(
                    p,
                    (4, y + 11, x - 10, 18),
                    name.split()[0],
                    11,
                    HOVER if label == (row.start, staff) else RULE,
                    RIGHT,
                    strong=True,
                )
            x += 39
            notes = [7, 4, 8, 5, 2, 6, 3] if bar["key"] > 0 else [3, 6, 2, 5, 1, 4, 0]
            for j in range(abs(bar["key"]) if kind != "P" else 0):
                k = notes[j] + (1 if kind == "G" else -1 if kind == "F" else 0)
                self.glyphs.draw(
                    p,
                    0xE262 if bar["key"] > 0 else 0xE260,
                    x + j * 10,
                    y + GAP * 4 - HALF * k,
                    INK,
                    0.88,
                )
            if row.start == 0:
                self.meter(p, bar["meter"], row.header - 12, y)
        if len(row.staffs) > 1:
            y = row.lines[row.staffs[0]]
            end = row.lines[row.staffs[-1]] + 40
            line(p, row.clef_x, y, row.clef_x, end)
            if self.d.get("part_name") == "Piano":
                self.glyphs.draw(p, 0xE000, row.clef_x - 9, end, INK, 3.0, end - y)
        self.bar_number(p, row.start)

    def bar_number(self, p, index):
        view = self.l.view
        caption = self.d["bars"][index]["number"]
        if view and view.expanded == index:
            caption = f"{caption}  ·  All notes"
        color = PURPLE if view and view.simplified else MUTED
        text(p, self.l.number_box(index), caption, 11, color, LEFT, strong=True)

    def rest(self, p, x, y, dur, full=False):
        base, dots, triple = sm.duration_type(dur)
        if full:
            base = 3840
            dots = 0
        center = y + (10 if base == 3840 else 20)
        self.glyphs.draw(p, REST[base], x, center, INK, 0.95)
        if dots:
            p.fillRect(QRectF(x + 9, center - 5, 2.7, 2.7), INK)

    def rests(self, p, measure, staff, bar):
        begin = bar["at"]
        end = begin + bar["dur"]
        at = begin
        y = measure.lines[staff]
        active = [
            n for n in self.l.music[measure.index] if n["staff"] == staff and n["dur"]
        ]
        if not active:
            self.rest(p, (measure.point(at) + measure.point(end)) * 0.5, y, 3840, True)
            return
        for n in active + [dict(at=end, dur=0)]:
            if at < n["at"]:
                for tick, duration in sm.rest_spans(at, n["at"]):
                    x = measure.point(tick)
                    w = measure.point(tick + duration) - x
                    if w >= 10:
                        self.rest(p, x + min(w * 0.25, 6), y, duration)
            at = max(at, n["at"] + n["dur"])

    def annotations(self, p, measure, bar, lyric_cues):
        for mark in self.l.marks[measure.index]:
            x = measure.point(mark["at"])
            staff = mark["staff"]
            y = measure.lines[staff]
            label = mark["text"]
            if mark["kind"] == "chord":
                text(p, (x - 5, y - 37, 76, 19), label, 13, INK, strong=True)
            elif mark["kind"] == "section":
                text(p, (x + 7, y - 59, 136, 18), label, 12, RULE, strong=True)
            elif mark["kind"] == "lyric":
                selected = (staff, mark["at"]) in lyric_cues
                area = (x - 7, y + 61, 7.7 * len(label) + 14, 18)
                if selected:
                    p.fillRect(QRectF(*area), QColor(119, 75, 224, 36))
                text(p, area, label, 12, PURPLE if selected else RULE, italic=True)
            elif mark["kind"] == "dynamics":
                text(
                    p,
                    (x - 7, y + 48, 55, 20),
                    label,
                    15,
                    INK,
                    serif=True,
                    italic=True,
                    strong=True,
                )
            elif mark["kind"] == "words":
                text(
                    p,
                    (x, y - 40, max(44, measure.right - x), 18),
                    label,
                    12,
                    RULE,
                    italic=True,
                )

    def note(self, p, h, color, selected=False, hover=False, drag=False):
        n = h.note
        x, y = h.x, h.y
        base, dots, triple = sm.duration_type(n["dur"])
        shape = 0xE0A2 if base == 3840 else 0xE0A3 if base == 1920 else 0xE0A4
        if selected or hover:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(
                QColor(119, 75, 224, 53) if selected else QColor(68, 151, 225, 42)
            )
            p.drawEllipse(QPointF(x, y), 11 * h.scale, 9 * h.scale)
            p.setBrush(Qt.BrushStyle.NoBrush)
        ledger(p, x, y, h.pos, color, h.scale)
        drum = self.d["staffs"][n["staff"]].get("kit")
        if drum and sm.sounding(self.d, n) in (42, 44, 46, 49, 51, 55):
            shape = 0xE0A9 if base < 1920 else 0xE0A8
        if h.accidental is not None and not drum:
            self.glyphs.draw(
                p,
                ACC[h.accidental],
                x - n.get("_shift", 0) - (13 + h.slot * 11) * h.scale,
                y,
                color,
                0.85 * h.scale,
            )
        self.glyphs.draw(p, shape, x, y, color, h.scale)
        for i in range(dots):
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(color)
            p.drawEllipse(
                QPointF(x + 10 + 5 * i, y - (5 if h.pos % 2 == 0 else 0)), 1.6, 1.6
            )
            p.setBrush(Qt.BrushStyle.NoBrush)
        if drag:
            return
        group = self.chords[n["id"], h.bar, n["at"]]
        up = self.directions.get(id(h), sum(a.pos for a in group) < 4 * len(group))
        direction = -1 if up else 1
        if (
            group[0] is h
            and (n["id"], h.bar, n["at"]) not in self.beamed
            and base < 3840
        ):
            anchor = group[-1] if up else group[0]
            far = group[0] if up else group[-1]
            stem = self.stem_x(group, up)
            tip = far.y + direction * 32 * h.scale
            line(p, stem, anchor.y, stem, tip, color, 1.26 * h.scale)
            tails = flags(n)
            if tails:
                self.glyphs.draw(
                    p,
                    0xE240 + 2 * (min(tails, 4) - 1) + (direction == 1),
                    stem + 5.25 * h.scale,
                    tip,
                    color,
                    h.scale,
                )
            if n.get("grace"):
                line(
                    p,
                    stem - 4,
                    (anchor.y + tip) / 2 + 4,
                    stem + 5,
                    (anchor.y + tip) / 2 - 5,
                    color,
                    1.0,
                )
            if triple:
                text(
                    p,
                    (x - 8, tip - 15 if up else tip + 1, 20, 14),
                    "3",
                    11,
                    color,
                    CENTER,
                    italic=True,
                )
        if n.get("lyric"):
            bottom = self.l.measures[h.bar].lines[n["staff"]] + 61
            length = math.ceil(7.7 * len(n["lyric"]) + 14)
            text(p, (x - 7, bottom, length, 18), n["lyric"], 12, color)
        for i, mark in enumerate(n.get("marks", [])):
            if mark not in MARKS:
                continue
            val = MARKS[mark]
            offset = 1 if up and mark not in ("trill-mark", "fermata") else -1
            base_y = y + (12 + 10 * i) * offset
            if mark in ("trill-mark", "fermata"):
                base_y = min(y - 11, self.l.measures[h.bar].lines[n["staff"]] - 6)
            self.glyphs.draw(p, val, x, base_y, color, 0.80)

    @staticmethod
    def stem_x(group, up):
        # A second straddles the stem. Both heads meet it even when the
        # stem points down and the top head was displaced to the right.
        return (min(h.x for h in group) + 5.3 * group[0].scale if up else
                max(h.x for h in group) - 5.3 * group[0].scale)

    def beam(self, p, heads, color):
        groups = [self.chords[h.note["id"], h.bar, h.note["at"]] for h in heads]
        positions = [h.pos for g in groups for h in g]
        up = sum(positions) < 4 * len(positions)
        side = -1 if up else 1
        vertices = [(g[-1] if up else g[0]) for g in groups]
        tips = [(g[0] if up else g[-1]).y for g in groups]
        edge = min(tips) - 29 if up else max(tips) + 29
        xs = [self.stem_x(group, up) for group in groups]
        slope = sm.limit((tips[-1] - tips[0]) / max(1, xs[-1] - xs[0]), -0.13, 0.13)
        ys = [edge + (x - 0.5 * (xs[0] + xs[-1])) * slope for x in xs]
        for x, y, h in zip(xs, ys, vertices):
            line(p, x, h.y, x, y, color, 1.25)
        levels = [flags(h.note) for h in heads]
        for i in range(len(xs) - 1):
            for depth in range(min(levels[i], levels[i + 1])):
                line(
                    p,
                    xs[i],
                    ys[i] - side * depth * 7,
                    xs[i + 1],
                    ys[i + 1] - side * depth * 7,
                    color,
                    4.0,
                )
        for i, level in enumerate(levels):
            shared = max(
                levels[i - 1] if i else 0, levels[i + 1] if i + 1 < len(levels) else 0
            )
            for depth in range(shared, level):
                x, y = xs[i], ys[i] - side * depth * 7
                d = 8 if i + 1 < len(levels) else -8
                line(p, x, y, x + d, y + d * slope, color, 4.0)

    def links(self, p, ri, row, selection):
        for left, right, kind, first, last in self.connections[ri]:
            side = 1 if (left.pos + right.pos) < 8 else -1
            x0 = left.x + 4 if ri == first else row.header
            x1 = right.x - 4 if ri == last else self.l.width - PAD
            y0 = (
                left.y
                if ri == first
                else row.lines[left.note["staff"]] + (41 if side > 0 else -1)
            )
            y1 = (
                right.y
                if ri == last
                else row.lines[right.note["staff"]] + (41 if side > 0 else -1)
            )
            # A tie crossing a line break stays at the pitch of its own
            # chord tone. Converging every tie on the same ledger line
            # obscures both the downbeat and the end of the previous row.
            if kind == "ties" and first != last:
                if ri == first:
                    y1 = y0
                elif ri == last:
                    y0 = y1
            amount = sm.limit(0.14 * (x1 - x0), 5, 12 if kind == "ties" else 23)
            offset = side * (8 if kind == "ties" else 12)
            color = (
                PURPLE
                if left.note["id"] in selection or right.note["id"] in selection
                else INK
            )
            curve(
                p, x0, y0 + offset, x1, y1 + offset, side * amount, color, side * 1.65
            )

    def loop_bracket(self, p, row, loop):
        """Only mark the active measures in the margin, outside the notes and lyrics."""
        first, last = loop
        if last < row.start or first >= row.end:
            return
        left = row.clef_x - 8 if first <= row.start else self.l.measures[first].x
        right = self.l.measures[min(last, row.end - 1)].right
        y = row.top + 1
        line(p, left, y, right, y, CURSOR, 2)
        if row.start <= first:
            line(p, left, y, left, y + 9, CURSOR, 2)
        if last < row.end:
            line(p, right, y, right, y + 9, CURSOR, 2)

    def draw(self, p, bounds, selection, hovered, section, playhead, focus, lyric_cues=(), label=None, loop=None):
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing)
        p.fillRect(bounds, PAPER)
        if bounds.top() < 70:
            self.title(p)
        if playhead is not None:
            hot, xx = self.l.anchor(playhead)
        else:
            hot = None
        first = self.l.row_at(bounds.top() - 70)
        end = self.l.row_at(bounds.bottom() + 70)
        for ri in range(first, end + 1):
            row = self.l.rows[ri]
            top = row.lines[row.staffs[0]]
            bottom = row.lines[row.staffs[-1]]
            for i in range(row.start, row.end):
                m = self.l.measures[i]
                if section is not None and i == section.index:
                    p.fillRect(
                        QRectF(
                            m.x, row.top + 3, m.right - m.x, row.bottom - row.top - 6
                        ),
                        QColor("#eee9fc"),
                    )
                    line(
                        p,
                        section.x,
                        top - 8,
                        section.x,
                        bottom + 48,
                        QColor("#ab8ef0"),
                        1.1,
                    )
                elif m is hot:
                    p.fillRect(
                        QRectF(
                            m.x, row.top + 3, m.right - m.x, row.bottom - row.top - 6
                        ),
                        QColor("#ecf8f5"),
                    )
                if i == focus:
                    bar = self.d["bars"][i]
                    step = sm.PPQ * 4 // bar["meter"][1]
                    for t in range(bar["at"] + step, bar["at"] + bar["dur"], step):
                        tx = m.point(t)
                        for staff in row.staffs:
                            y = row.lines[staff]
                            line(p, tx, y - 9, tx, y + 49, QColor("#e7e5ee"), 1.0)
            self.header(p, row, label)
            if loop is not None:
                self.loop_bracket(p, row, loop)
            for i in range(row.start, row.end):
                m = self.l.measures[i]
                b = self.d["bars"][i]
                if self.d.get("band") and i != row.start:
                    self.bar_number(p, i)
                for staff in row.staffs:
                    y = row.lines[staff]
                    if m.signature:
                        self.meter(p, b["meter"], m.x + 15, y)
                    self.rests(p, m, staff, b)
                    line(p, m.right, y, m.right, y + 40, INK, 1.0)
                if self.d.get("part_name") == "Piano":
                    line(
                        p, m.right, row.lines[0], m.right, row.lines[-1] + 40, INK, 1.05
                    )
                self.annotations(p, m, b, lyric_cues)
                for h in self.l.heads[i]:
                    uid = h.note["id"]
                    color = (
                        PURPLE if uid in selection else HOVER if uid == hovered else INK
                    )
                    self.note(p, h, color, uid in selection, uid == hovered)
                for group in self.beams[i]:
                    self.beam(
                        p,
                        group,
                        PURPLE
                        if all(h.note["id"] in selection for h in group)
                        else INK,
                    )
            self.links(p, ri, row, selection)
            if hot and hot.row == ri:
                line(p, xx, top - 12, xx, bottom + 50, CURSOR, 1.9)
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(CURSOR)
                p.drawEllipse(QPointF(xx, top - 12), 3.1, 3.1)
                p.setBrush(Qt.BrushStyle.NoBrush)
