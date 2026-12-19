"""Pointer, keyboard and context-menu interactions on the Scorework staff."""

from __future__ import annotations

from PyQt6.QtCore import QEvent, QPointF, QRectF, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QColor, QCursor, QPainter, QPen
from PyQt6.QtWidgets import QApplication, QInputDialog, QMenu, QToolTip, QWidget

from sheet_layout import HALF, Layout
from sheet_paint import Engraver, PURPLE, HOVER, ledger, line
import sheet_model as sm
import sheet_words

CTRL = Qt.KeyboardModifier.ControlModifier
SHIFT = Qt.KeyboardModifier.ShiftModifier
LEFT = Qt.MouseButton.LeftButton
RIGHT = Qt.MouseButton.RightButton
KEY = Qt.Key


def minute(value):
    tenths = max(0, round(value * 10))
    return f"{tenths // 600}:{(tenths // 10) % 60:02d}.{tenths % 10}"


class Canvas(QWidget):
    changed = pyqtSignal(str)
    hint = pyqtSignal(str)
    seek = pyqtSignal(int)
    focusBar = pyqtSignal(int)
    zoomRequested = pyqtSignal(float)
    exportRequested = pyqtSignal()
    playRequested = pyqtSignal()
    insertRequested = pyqtSignal()
    HOTKEYS = (
        "Right-click to add   ·   Drag notes to move   ·   Drag empty space to select"
    )

    def __init__(self, area, model, glyphs):
        super().__init__()
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAccessibleName("Editable score")
        self.setAccessibleDescription("Ctrl and left or right selects a note. Enter opens note actions. Insert adds a note.")
        self.keyboard_note = None
        self.keyboard_anchor = None
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent)
        self.area = area
        self.model = model
        self.glyphs = glyphs
        self.map = None
        self.engraver = None
        self.scale = 1.0
        self.grid = 240
        self.duration = 960
        self.hovered = None
        self.pointer = None
        self.section = None
        self.playhead = None
        self.clock = "audio"
        self.last_rect = None
        self.context = None
        self.clear_press()
        self.edge_timer = QTimer(self)
        self.edge_timer.setInterval(30)
        self.edge_timer.timeout.connect(self.scroll_drag)
        self.hover_timer = QTimer(self)
        self.hover_timer.setSingleShot(True)
        self.hover_timer.setInterval(24)
        self.hover_timer.timeout.connect(self.refresh_hover)
        for bar in (self.area.horizontalScrollBar(), self.area.verticalScrollBar()):
            bar.valueChanged.connect(self.scrolled)
        QApplication.instance().installEventFilter(self)

    def dimensions(self, force=False, anchor=None):
        logical = max(414, round(self.area.viewport().width() / self.scale))
        if (
            not force
            and self.map
            and self.map.width == logical
            and self.width() == round(logical * self.scale)
        ):
            return
        vbar = self.area.verticalScrollBar()
        offset = 0
        if self.map and anchor is None and vbar.value() > 12:
            row = self.map.rows[self.map.row_at(vbar.value() / self.scale + 24)]
            anchor = row.start
            offset = vbar.value() - row.top * self.scale
        self.map = Layout(self.model, logical)
        self.engraver = Engraver(self.map, self.glyphs)
        self.setFixedSize(
            round(self.map.width * self.scale), round(self.map.height * self.scale)
        )
        if self.section is not None:
            m = self.map.measures[self.section.index]
            self.section.x = m.point(self.section.tick)
            self.section.y = m.height(self.section.staff, self.section.step)
        if anchor is not None:
            row = self.map.rows[self.map.measures[anchor].row]
            vbar.setValue(max(0, round(row.top * self.scale + offset)))
        self.last_rect = None
        self.hovered = None
        self.pointer = None
        self.update()

    def clear_press(self):
        self.origin = None
        self.anchor = None
        self.active = None
        self.moving = False
        self.marquee = None
        self.ghost = {}
        self.extend = set()
        self.single = False
        self.drag_point = None
        if hasattr(self, "edge_timer"):
            self.edge_timer.stop()

    def paintEvent(self, event):
        if not self.engraver:
            return
        p = QPainter(self)
        p.scale(self.scale, self.scale)
        r = event.rect()
        visible = QRectF(
            r.x() / self.scale,
            r.y() / self.scale,
            r.width() / self.scale,
            r.height() / self.scale,
        )
        self.engraver.draw(
            p,
            visible,
            self.model.selection,
            self.hovered,
            self.section,
            self.playhead,
            self.pointer.index if self.pointer else None,
        )
        if self.marquee is not None:
            pen = QPen(PURPLE, 1.0, Qt.PenStyle.DashLine)
            p.setPen(pen)
            p.setBrush(QColor(119, 70, 200, 30))
            p.drawRect(self.marquee)
        if self.ghost:
            for n in self.ghost.values():
                m, x = self.map.anchor(n["at"])
                y = m.height(n["staff"], n["step"])
                self.preview_head(
                    p, x, y, n["step"] - m.bottom[n["staff"]], PURPLE, n["dur"]
                )
        elif (
            self.pointer
            and self.origin is None
            and not self.hovered
            and not self.context
        ):
            spot = self.pointer
            m = self.map.measures[spot.index]
            p.setOpacity(0.38)
            self.preview_head(
                p,
                spot.x,
                spot.y,
                spot.step - m.bottom[spot.staff],
                HOVER,
                self.duration,
            )
        p.end()

    def preview_head(self, p, x, y, pos, color, dur):
        ledger(p, x, y, pos, color)
        base = sm.duration_type(dur)[0]
        self.glyphs.draw(
            p,
            0xE0A2 if base == 3840 else 0xE0A3 if base == 1920 else 0xE0A4,
            x,
            y,
            color,
        )
        if base < 3840:
            s = 1 if pos <= 4 else -1
            line(p, x + 5 * s, y, x + 5 * s, y - 30 * s, color, 1.3)

    def position(self, ev):
        return ev.position() / self.scale

    def note_info(self, n):
        b = sm.bar_for(self.model.data, n["at"])
        sec = sm.seconds(self.model.data, n["at"], self.clock)
        beat = (n["at"] - b["at"]) / (sm.PPQ * 4 / b["meter"][1]) + 1.0
        name = self.model.data["staffs"][n["staff"]]["name"]
        details = [
            sm.note_name(n, self.model.data),
            sm.length_name(n["dur"]),
            name,
            f"Bar {b['number']}",
            f"Beat {beat:.3g}",
            minute(sec),
        ]
        if n.get("lyric"):
            details.append(n["lyric"])
        details.extend(mark.replace("-", " ").title() for mark in n.get("marks", []))
        return "  ·  ".join(details)

    def selection_info(self):
        notes = self.model.events()
        if len(notes) == 1:
            return self.note_info(notes[0])
        if notes:
            return f"{len(notes)} notes   ·   Right-click for group actions   ·   Drag any selected note to move"
        if self.section:
            bar = self.model.data["bars"][self.section.index]
            return f"Bar {bar['number']}   ·   {minute(sm.seconds(self.model.data, self.section.tick, self.clock))}   ·   Right-click to add a note"
        return self.HOTKEYS

    def show_hint(self):
        if self.hovered and self.hovered in self.model.notes:
            self.hint.emit(self.note_info(self.model.notes[self.hovered]))
        elif self.pointer and not self.model.selection:
            spot = self.pointer
            bar = self.model.data["bars"][spot.index]
            name = sm.note_name(
                {
                    "step": spot.step,
                    "alter": sm.key_alter(
                        spot.step, sm.key_at(self.model.data, spot.tick)
                    ),
                    "staff": spot.staff,
                },
                self.model.data,
            )
            self.hint.emit(
                f"Bar {bar['number']}   ·   {name}   ·   {minute(sm.seconds(self.model.data, spot.tick, self.clock))}   ·   Click to seek   ·   Right-click to add"
            )
        else:
            self.hint.emit(self.selection_info())

    def mouseMoveEvent(self, event):
        if not self.map or self.context:
            return
        point = self.position(event)
        if self.origin is not None:
            threshold = (
                min(QApplication.startDragDistance(), 3.4 * self.scale)
                if self.active
                else QApplication.startDragDistance()
            )
            if (
                point - self.origin
            ).manhattanLength() * self.scale >= threshold or self.moving:
                self.moving = True
                self.drag_point = self.mapTo(
                    self.area.viewport(), event.position().toPoint()
                )
                self.drag(point)
                self.edge_timer.start()
            return
        self.keyboard_note = None
        self.update_hover(point)

    def scrolled(self):
        if self.origin is not None or not self.isVisible():
            return
        self.hovered = self.pointer = None
        self.unsetCursor()
        QToolTip.hideText()
        self.update()
        self.hover_timer.start()

    def refresh_hover(self):
        if self.origin is not None or self.context or not self.isVisible():
            return
        if self.keyboard_note in self.model.selection:
            self.show_hint()
            return
        pt = QCursor.pos()
        viewport = self.area.viewport()
        if viewport.rect().contains(viewport.mapFromGlobal(pt)):
            self.update_hover(QPointF(self.mapFromGlobal(pt)) / self.scale)
        self.show_hint()

    def update_hover(self, point):
        h = self.map.hit(point.x(), point.y())
        uid = h.note["id"] if h else None
        slot = self.map.locate(point.x(), point.y(), self.grid)
        if self.hovered != uid:
            QToolTip.hideText()
        if uid != self.hovered or slot != self.pointer:
            self.hovered = uid
            self.pointer = slot
            self.setCursor(
                Qt.CursorShape.OpenHandCursor
                if uid
                else Qt.CursorShape.CrossCursor
                if slot
                else Qt.CursorShape.ArrowCursor
            )
            self.show_hint()
            self.update()

    def event(self, e):
        if e.type() == QEvent.Type.ToolTip and self.hovered in self.model.notes:
            QToolTip.showText(
                e.globalPos(),
                self.note_info(self.model.notes[self.hovered])
                + "\nDrag to move  ·  Delete to remove  ·  Right-click to change",
                self,
            )
            return True
        return super().event(e)

    def leaveEvent(self, event):
        if self.origin is None:
            self.hovered = None
            self.pointer = None
            self.show_hint()
            self.update()

    def scroll_drag(self):
        if not self.moving or self.drag_point is None:
            return
        viewport = self.area.viewport()
        moved = False
        for pos, extent, bar in (
            (self.drag_point.y(), viewport.height(), self.area.verticalScrollBar()),
            (self.drag_point.x(), viewport.width(), self.area.horizontalScrollBar()),
        ):
            delta = (
                pos - 20 if pos < 20 else pos - extent + 20 if pos > extent - 20 else 0
            )
            if delta:
                bar.setValue(bar.value() + sm.limit(delta, -17, 17))
                moved = True
        if moved:
            self.drag(QPointF(self.mapFrom(viewport, self.drag_point)) / self.scale)

    def drag(self, point):
        if self.active:
            n = self.active.note
            # Keep the notehead attached to the original grab point, even on
            # an offset chord tone. A drag across rows should land on the
            # equivalent step of the new system without jumping an octave.
            mx = self.map.measures[self.active.bar]
            x = mx.point(n["at"]) + (point.x() - self.origin.x())
            y = self.active.y + (point.y() - self.origin.y())
            fixed = n["staff"] if abs(point.y() - self.origin.y()) < 3 else None
            spot = self.map.locate(x, y, self.grid, True, staff=fixed)
            # Tiny hand tremors must not pull a vertical drag off a tuplet,
            # or change a sharp into a natural during a horizontal drag.
            dt = (
                spot.tick - n["at"]
                if abs(point.x() - self.origin.x()) > 4 or spot.index != self.active.bar
                else 0
            )
            dstep = 0 if abs(point.y() - self.origin.y()) < 3 else spot.step - n["step"]
            if len(self.model.selection) > 1:
                if (
                    spot.staff != n["staff"]
                    and self.map.measures[spot.index].row
                    == self.map.measures[self.active.bar].row
                ):
                    dstep = round((self.origin.y() - point.y()) / HALF)
                low, high = -128, 128
                for item in self.model.events():
                    m, _ = self.map.anchor(
                        sm.limit(item["at"] + dt, 0, sm.end_time(self.model.data) - 1)
                    )
                    cur = item["step"] - m.bottom[item["staff"]]
                    low = max(low, min(0, -9 - cur))
                    high = min(high, max(0, 17 - cur))
                dstep = sm.limit(dstep, low, high)
            self.ghost = self.model.moved(dt, dstep, spot.staff)
            self.hint.emit(
                self.note_info(self.ghost[n["id"]])
                if self.ghost
                else "That slot already contains a note at this pitch."
            )
            self.setCursor(
                Qt.CursorShape.ClosedHandCursor
                if self.ghost
                else Qt.CursorShape.ForbiddenCursor
            )
        else:
            self.marquee = QRectF(self.origin, point).normalized()
            a = self.marquee
            self.model.selection = self.extend | self.map.group(
                a.left(), a.top(), a.right(), a.bottom()
            )
            self.hint.emit(self.selection_info())
        self.update()

    def grouped_at(self, point):
        if len(self.model.selection) < 2:
            return False
        if self.last_rect and self.last_rect.adjusted(-4, -4, 4, 4).contains(point):
            return True
        row = self.map.rows[self.map.row_at(point.y())]
        heads = [
            h
            for i in range(row.start, row.end)
            for h in self.map.heads[i]
            if h.note["id"] in self.model.selection
        ]
        if len(heads) < 2:
            return False
        return (
            min(h.x for h in heads) - 10 <= point.x() <= max(h.x for h in heads) + 10
            and min(h.y for h in heads) - 15
            <= point.y()
            <= max(h.y for h in heads) + 15
        )

    def mousePressEvent(self, event):
        if event.button() not in (LEFT, RIGHT) or not self.map:
            return
        self.keyboard_note = self.keyboard_anchor = None
        self.setFocus(Qt.FocusReason.MouseFocusReason)
        QToolTip.hideText()
        pt = self.position(event)
        head = self.map.hit(pt.x(), pt.y())
        uid = head.note["id"] if head else None
        slot = self.map.locate(pt.x(), pt.y(), self.grid)
        selected = self.model.selection
        more = bool(event.modifiers() & (SHIFT | CTRL))
        self.clear_press()
        if event.button() == RIGHT:
            if uid or self.grouped_at(pt):
                if uid and uid not in selected:
                    self.model.selection = {uid}
                    self.last_rect = None
                self.section = None
                self.open_menu(event.globalPosition().toPoint())
            elif slot:
                self.section = None
                self.do(
                    "Add note",
                    lambda: self.model.add(
                        slot.tick, self.duration, slot.step, slot.staff
                    ),
                )
            self.update()
            return
        self.origin = pt
        self.anchor = slot
        self.active = head
        self.pointer = None
        self.hovered = None
        self.section = None
        self.extend = selected.copy() if more else set()
        if uid:
            if more:
                self.model.selection = selected.symmetric_difference({uid})
                if uid not in self.model.selection:
                    self.clear_press()
            elif uid not in selected:
                self.model.selection = {uid}
            else:
                self.single = True
        else:
            self.model.selection = self.extend.copy()
        self.last_rect = None
        self.hint.emit(self.selection_info())
        self.update()

    def mouseReleaseEvent(self, event):
        if event.button() != LEFT or self.origin is None:
            return
        if self.moving and self.active:
            self.drag(self.position(event))
            if self.ghost:
                moves = self.ghost
                self.do("Move notes", lambda: self.model.commit("Move notes", moves))
        elif self.moving:
            self.drag(self.position(event))
            self.last_rect = self.marquee
        elif self.active:
            if self.single:
                self.model.selection = {self.active.note["id"]}
        elif self.anchor and not self.extend:
            self.section = self.anchor
            self.focusBar.emit(self.anchor.index)
            self.seek.emit(self.anchor.tick)
        self.clear_press()
        self.unsetCursor()
        self.hint.emit(self.selection_info())
        self.update()

    def do(self, label, operation):
        try:
            if operation():
                self.section = None
                self.dimensions(True)
                self.changed.emit(label)
                self.hint.emit(self.selection_info())
            else:
                self.hint.emit(self.selection_info())
        except ValueError as exc:
            self.hint.emit(str(exc))
        self.update()

    def undo(self):
        self.clear_press()
        self.do("Undo", self.model.undo)

    def redo(self):
        self.clear_press()
        self.do("Redo", self.model.redo)

    def edit_lyric(self, note):
        value, ok = QInputDialog.getText(
            self,
            "Edit sheet lyric",
            "Word or syllable for this note. End with a hyphen to continue on the next note.\n"
            "Leave blank to remove the text. This changes the sheet only.",
            text=note.get("lyric", ""),
        )
        return ok and self.model.lyrics({note["id"]: value})

    def edit_word(self, word):
        pieces = [m[0].rstrip("-,.!?") for n, m in word["fragments"]]
        value, ok = QInputDialog.getText(
            self,
            "Edit whole word",
            "Enter a word for these notes. It will be split across the existing syllable positions.",
            text="".join(pieces),
        )
        return ok and self.model.lyrics(sheet_words.spell(word, value.strip()))

    def open_menu(self, pos):
        menu = QMenu(self)
        menu.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.context = menu

        def hidden():
            self.context = None
            self.update()

        menu.aboutToHide.connect(hidden)

        def action(parent, label, fn, tick=None):
            a = parent.addAction(label)
            if tick is not None:
                a.setCheckable(True)
                a.setChecked(tick)
            a.triggered.connect(lambda checked=False: self.do(label, fn))
            return a

        notes = self.model.events()
        if not notes:
            return
        menu.addSection(
            f"{len(notes)} notes"
            if len(notes) > 1
            else sm.note_name(notes[0], self.model.data)
            + "   ·   "
            + sm.length_name(notes[0]["dur"])
        )
        if len(notes) > 1:
            action(menu, "Connect with a slur", lambda: self.model.connect("slurs"))
            action(menu, "Tie matching pitches", lambda: self.model.connect("ties"))
            action(menu, "Beam short notes", lambda: self.model.connect("beams"))
        if any(
            self.model.selection.intersection(g)
            for k in ("ties", "slurs", "beams")
            for g in self.model.data[k]
        ):
            action(menu, "Remove connections", self.model.disconnect)
        menu.addSeparator()
        length = menu.addMenu("Note type")
        for label, value in sm.LENGTHS.items():
            action(
                length,
                label,
                lambda v=value: self.model.duration(v),
                all(n["dur"] == value for n in notes),
            )
        length.addSeparator()
        action(
            length,
            "Dotted",
            self.model.duration,
            all(sm.duration_type(n["dur"])[1] > 0 for n in notes),
        )
        for name, value in (
            ("Quarter triplet", 640),
            ("Eighth triplet", 320),
            ("16th triplet", 160),
        ):
            action(
                length,
                name,
                lambda v=value: self.model.duration(v),
                all(n["dur"] == value for n in notes),
            )
        marks = menu.addMenu("Articulation")
        for m in sm.ARTICULATIONS:
            action(
                marks,
                m.replace("-", " ").title(),
                lambda tag=m: self.model.articulation(tag),
                all(m in n.get("marks", []) for n in notes),
            )
        drum = [sm.channel(self.model.data, n["staff"]) == 9 for n in notes]
        if all(drum):
            sounds = menu.addMenu("Drum sound")
            for step, (key, name) in sorted(
                sm.KIT.items(), key=lambda entry: entry[1][0]
            ):
                action(
                    sounds,
                    name,
                    lambda s=step: self.model.drum(s),
                    all(n["step"] == step for n in notes),
                )
        pitch = menu.addMenu("Pitch")
        pitch.menuAction().setVisible(not any(drum))
        for name, value in (("Sharp", 1), ("Natural", 0), ("Flat", -1)):
            action(
                pitch,
                name,
                lambda v=value: self.model.accidental(v),
                all(n["alter"] == value for n in notes),
            )
        pitch.addSeparator()
        for name, value in (
            ("Up a semitone", 1),
            ("Down a semitone", -1),
            ("Up an octave", 12),
            ("Down an octave", -12),
        ):
            action(pitch, name, lambda v=value: self.model.transpose(v))
        menu.addSeparator()
        if len(notes) == 1:
            action(menu, "Edit lyric…", lambda: self.edit_lyric(notes[0]))
            if notes[0].get("lyric"):
                word = sheet_words.whole_word(self.model.snapshot(), notes[0]["id"])
                if word:
                    action(menu, "Edit whole word…", lambda: self.edit_word(word))
        elif any(n.get("lyric") for n in notes):
            action(
                menu,
                "Clear selected lyrics",
                lambda: self.model.lyrics({n["id"]: "" for n in notes}),
            )
        menu.addAction("Jump to selection").triggered.connect(
            lambda checked=False: self.seek.emit(notes[0]["at"])
        )
        action(
            menu,
            "Delete selected notes" if len(notes) > 1 else "Delete note",
            self.model.remove,
        )
        menu.popup(pos)
        self.hint.emit(self.selection_info())

    def delete(self):
        if self.origin is not None:
            return
        ids = (
            {self.hovered}
            if self.hovered and self.hovered in self.model.notes
            else self.model.selection.copy()
        )
        if ids:
            self.do("Delete", lambda: self.model.remove(ids))

    def eventFilter(self, obj, e):
        if (
            e.type() == QEvent.Type.KeyPress
            and self.isVisible()
            and not self.context
            and QApplication.activeWindow() == self.window()
        ):
            if e.key() == KEY.Key_Delete and self.hovered and not e.modifiers():
                if not e.isAutoRepeat():
                    self.delete()
                return True
        return super().eventFilter(obj, e)

    def select_adjacent(self, direction, extend=False):
        if not self.map or not self.model.notes:
            self.hint.emit("Press Insert to add a note.")
            return
        notes = sorted(self.model.notes.values(), key=sm.note_order)
        ids = [note["id"] for note in notes]
        selected = self.model.selection
        current = self.keyboard_note
        if current not in selected or current not in ids:
            choices = [n for n in ids if n in selected]
            current = (choices[-1] if direction > 0 else choices[0]) if choices else None
        if current:
            start = ids.index(current)
            idx = sm.limit(start + direction, 0, len(notes)-1)
        else:
            at = self.section.tick if self.section else self.playhead
            if at is None:
                top = self.area.verticalScrollBar().value() / self.scale
                bar = self.map.rows[self.map.row_at(top + 24)].start
                at = self.model.data["bars"][bar]["at"]
            idx = next((i for i,n in enumerate(notes) if n["at"] >= at), len(notes)-1)
            if direction < 0 and notes[idx]["at"] > at:
                idx = max(0, idx-1)
        if not extend or self.keyboard_anchor not in selected:
            self.keyboard_anchor = current if extend and current else ids[idx]
        start, end = sorted([ids.index(self.keyboard_anchor), idx])
        self.keyboard_note = ids[idx]
        self.model.selection = set(ids[start:end+1])
        self.section = self.pointer = self.hovered = self.last_rect = None
        head = self.map.by_id[self.keyboard_note][0]
        self.area.ensureVisible(round(head.x*self.scale), round(head.y*self.scale), 45, 50)
        self.focusBar.emit(head.bar)
        detail = self.selection_info()
        self.setAccessibleDescription(detail)
        self.hint.emit(detail)
        self.update()

    def keyPressEvent(self, e):
        key = e.key()
        ctrl = bool(e.modifiers() & CTRL)
        shift = bool(e.modifiers() & SHIFT)
        if key in (KEY.Key_Delete, KEY.Key_Backspace) and not ctrl:
            if not e.isAutoRepeat():
                self.delete()
        elif key == KEY.Key_Escape:
            self.clear_press()
            self.model.selection.clear()
            self.section = None
            self.last_rect = None
            self.hint.emit(self.HOTKEYS)
            self.update()
        elif ctrl and key == KEY.Key_Z:
            self.redo() if shift else self.undo()
        elif ctrl and key == KEY.Key_Y:
            self.redo()
        elif ctrl and key == KEY.Key_A:
            self.model.selection = set(self.model.notes)
            self.hint.emit(self.selection_info())
            self.update()
        elif ctrl and key == KEY.Key_S:
            self.exportRequested.emit()
        elif key == KEY.Key_Space:
            self.playRequested.emit()
        elif key == KEY.Key_Insert:
            self.insertRequested.emit()
        elif ctrl and key in (KEY.Key_Left, KEY.Key_Right):
            self.select_adjacent(-1 if key == KEY.Key_Left else 1, shift)
        elif key in (KEY.Key_Left, KEY.Key_Right) and self.model.selection:
            dt = (-1 if key == KEY.Key_Left else 1) * self.grid
            moves = self.model.moved(dt, 0)
            if moves:
                self.do("Nudge notes", lambda: self.model.commit("Nudge notes", moves))
        elif key in (KEY.Key_Up, KEY.Key_Down) and self.model.selection:
            amount = (1 if key == KEY.Key_Up else -1) * (12 if shift else 1)
            self.do("Transpose", lambda: self.model.transpose(amount))
        elif (key in (KEY.Key_Menu, KEY.Key_Return, KEY.Key_Enter)
              or (shift and key == KEY.Key_F10)) and self.model.selection:
            head = self.map.by_id[self.model.events()[0]["id"]][0]
            self.open_menu(
                self.mapToGlobal((QPointF(head.x, head.y) * self.scale).toPoint())
            )
        else:
            super().keyPressEvent(e)

    def wheelEvent(self, event):
        if event.modifiers() & CTRL:
            self.zoomRequested.emit(1.13 if event.angleDelta().y() > 0 else 1 / 1.13)
            event.accept()
        else:
            event.ignore()
