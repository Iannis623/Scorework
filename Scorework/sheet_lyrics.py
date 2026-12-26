"""Fit saved lead captions to Scorework notation, without touching the audio."""

from bisect import bisect_left
from collections import defaultdict
from dataclasses import dataclass
from difflib import SequenceMatcher
import json
import math
import re

from lyric_reference import without_replies
import sheet_model as sm
import sheet_read
import sheet_words
import stem_audio
import word_edits as we


def sources(session):
    """Only the project's lead and most recent complete vocal score are live."""
    latest = stem_audio.generated(session)
    paths = [session / "Lead sheet.abc"]
    if latest:
        paths.append(latest / "Vocal lead sheet.abc")
    return [p for p in paths if p.is_file()]


@dataclass
class Slot:
    start: float
    word: str
    parts: tuple = ()  # (original note ID, printed syllable) pairs


def lines(text):
    """Keep blank stops. Parenthesized lines belong to the response singer."""
    rows = []
    for line in text.splitlines():
        match = we.TIMED.fullmatch(line)
        if not match:
            continue
        minutes, seconds = match[1].strip("[] \t").split(":")
        t = 60 * int(minutes) + float(seconds)
        raw = match[2].strip()
        body = without_replies(re.sub(r"\[[^\[\]]*\]", "", raw)).strip()
        if raw and not body:
            continue
        if not math.isfinite(t) or (rows and t < rows[-1][0]):
            raise ValueError("Check the lyric timestamps.")
        tokens = [word for word in body.split() if we.clean(word)]
        if rows and t == rows[-1][0]:
            rows[-1][1].extend(tokens)
        else:
            rows.append((t, tokens))
    return rows


def original(base, folder, staff):
    """Match printed syllables to the actual word clock, including omitted words."""
    printed = [
        Slot(w["time"], w["key"], tuple((n["id"], m[0]) for n, m in w["fragments"]))
        for w in sheet_words.words(base) if w["staff"] == staff
    ]
    path = folder / "Words.json"
    if not path.is_file():
        return printed
    words = [
        Slot(float(w["start"]), w["word"])
        for w in json.loads(path.read_bytes())
        if not w.get("backing") and we.clean(w["word"])
    ]
    if not words:
        return printed
    if any(not math.isfinite(w.start) for w in words):
        raise ValueError("Invalid word timing.")
    words.sort(key=lambda w: w.start)
    # The engraver can omit whole passages. Never let a missing word pull
    # the next verse (especially a repeated chorus) onto the wrong notes.
    cursor = 0
    for slot in words:
        while cursor < len(printed) and printed[cursor].start < slot.start - 1.3:
            cursor += 1
        key = we.clean(slot.word)
        for j in range(cursor, len(printed)):
            note = printed[j]
            if note.start > slot.start + 1.3:
                break
            if note.word == key:
                slot.parts = note.parts
                cursor = j + 1
                break
    return words


def replacements(before, after):
    """Keep both neighbors anchored when inserting or removing a word."""
    if len(before) == len(after):
        return dict(enumerate(before))
    matches = SequenceMatcher(
        None, [we.clean(s.word) for s in before], [we.clean(s) for s in after],
        autojunk=False,
    )
    return {
        j: before[i]
        for _, a, b, x, y in matches.get_opcodes()
        for i, j in zip(range(a, b), range(x, y))
    }


def revise(slots, source, target, stop):
    """Use the line boundaries before spelling, so one repeat stays local."""
    times = [s.start for s in slots]
    # Aligned attacks can come just before their displayed LRC timestamp.
    # Use the actual line membership when we have the original transcript.
    if [we.clean(w) for _, row in source for w in row] == [we.clean(s.word) for s in slots]:
        times = [t for t, row in source for _ in row]
    same_rows = len(source) == len(target)
    cuts = [t for t, _ in (source if same_rows else target)]
    indices = [bisect_left(times, t - 0.015) for t in cuts] + [len(slots)]
    for i, (start, row) in enumerate(target):
        if not row:
            continue
        end = target[i + 1][0] if i + 1 < len(target) else stop
        if start > stop + 0.25:
            raise ValueError("A lyric starts beyond the end of the sheet.")
        prior = slots[indices[i] : indices[i + 1]]
        matched = replacements(prior, row)
        shift = start - cuts[i]
        # A new phrase can have no word timings at all. Spread it between
        # known neighbors, without stretching it across an instrumental break.
        limit = min(end, start + max(0.5, len(row) * 0.45))
        prev = -1
        left = start
        for j in [*matched, len(row)]:
            slot = matched.get(j)
            right = min(end, slot.start + shift) if slot else max(left + 0.4, limit)
            for k in range(prev + 1, j):
                fraction = (k - max(0, prev)) / (j - max(0, prev))
                yield Slot(min(end, left + (right - left) * fraction), row[k])
            if slot:
                yield Slot(right, row[j], slot.parts if abs(shift) < 0.015 else ())
                prev, left = j, right


def syllables(slot):
    shown = [part for _, part in slot.parts]
    if "".join(part.removesuffix("-") for part in shown) == slot.word:
        return shown
    return sheet_words.distribute(slot.word, len(shown))


def placement(base, staff, slots):
    """Preserve note identities. Print words in rests as timed cues, never as notes."""
    following = {b for _, b in base["ties"]}
    notes = sorted(
        (n for n in base["notes"] if n["staff"] == staff and n["id"] not in following),
        key=sm.note_order,
    )
    ticks = [n["at"] for n in notes]
    positions = {n["id"]: n["at"] for n in base["notes"] if n["staff"] == staff}
    # An inserted word must fit between the last syllable of its predecessor
    # and the first syllable of its successor, even on a shared attack.
    slots = list(slots)
    boundaries = [sm.end_time(base) - 1]
    for slot in reversed(slots):
        boundaries.append(positions[slot.parts[0][0]] if slot.parts else boundaries[-1])
    labels = defaultdict(list)
    cues = defaultdict(list)
    left = 0
    for slot in slots:
        boundaries.pop()
        if slot.parts:
            for (uid, _), part in zip(slot.parts, syllables(slot)):
                labels[uid].append(part)
                left = positions[uid]
            continue
        right = boundaries[-1]
        t = sm.limit(sm.ticks(base, slot.start), left, right)
        j = bisect_left(ticks, t)
        nearest = min(
            (i for i in (j - 1, j) if 0 <= i < len(notes) and left <= ticks[i] <= right),
            key=lambda i: abs(ticks[i] - t), default=None,
        )
        if nearest is not None and (
            ticks[nearest] == t or abs(sm.seconds(base, ticks[nearest]) - slot.start) <= 0.65
        ):
            labels[notes[nearest]["id"]].append(slot.word)
            left = ticks[nearest]
        else:
            cues[t].append(slot.word)
            left = t
    marks = [
        dict(kind="lyric", at=t, staff=staff, text=" ".join(row))
        for t, row in sorted(cues.items())
    ]
    return {uid: " ".join(row) for uid, row in labels.items()}, marks


def protected_notes(base, model, staff, labels):
    """Keep both ends of a split word if one syllable was edited or removed."""
    blocked = set()
    links = defaultdict(set)
    previous = [None, None]
    for n in sorted(base["notes"], key=sm.note_order):
        if n["staff"] != staff:
            continue
        uid = n["id"]
        current = model.notes.get(uid, {})
        before = current.get("cue_lyric", n.get("lyric", ""))
        after = labels.get(uid, "")
        if current.get("staff") != staff or current.get("lyric", "") not in (before, after):
            blocked.add(uid)
        for i, caption in enumerate((before, after)):
            if not caption:
                continue
            if previous[i] is not None:
                links[uid].add(previous[i])
                links[previous[i]].add(uid)
            previous[i] = uid if caption.endswith("-") else None
    todo = list(blocked)
    while todo:
        for other in links[todo.pop()] - blocked:
            blocked.add(other)
            todo.append(other)
    return blocked


def apply(base, model, folder, text):
    """One undoable edit. Preserve pitch/time edits and handwritten syllables."""
    staff = next((i for i, s in enumerate(base["staffs"]) if s["program"] == 53), None)
    if staff is None:
        raise ValueError("This sheet has no vocal staff.")
    target = lines(text)
    if not any(row for _, row in target):
        raise ValueError("No timed lead words to place.")
    source = folder / "Lyrics.lrc"
    source = lines(source.read_text(encoding="utf-8-sig")) if source.is_file() else []
    stop = sm.seconds(base, sm.end_time(base))
    slots = revise(original(base, folder, staff), source, target, stop)
    labels, cues = placement(base, staff, slots)
    blocked = protected_notes(base, model, staff, labels)
    edits = {}
    skipped = 0
    for n in base["notes"]:
        if n["staff"] != staff:
            continue
        uid = n["id"]
        current = model.notes.get(uid)
        old = n.get("lyric", "")
        wanted = labels.get(uid, "")
        if uid in blocked:
            if not wanted and not (current and current.get("lyric")):
                continue
            skipped += 1
            continue
        if current.get("lyric", "") == wanted:
            continue
        if len(wanted) > 160 or not wanted.isprintable():
            raise ValueError("Shorten the lyric on this note.")
        update = current.copy()
        if wanted:
            update["lyric"] = wanted
        else:
            update.pop("lyric", None)
        # The next save can replace this spelling, but must leave a later
        # right-click correction alone. Undo restores both values together.
        if wanted != old:
            update["cue_lyric"] = wanted
        else:
            update.pop("cue_lyric", None)
        edits[uid] = update
    marks = [m for m in model.data["marks"] if m["kind"] != "lyric"] + cues
    changed = model.commit("Update sheet lyrics", edits, {"marks": marks})
    return changed, skipped


def update_draft(session, source, text):
    """Update an unopened lead sheet without starting a worker or a singer."""
    base = sheet_read.abc(source)
    if not base["bars"]:
        raise ValueError("No measures in this sheet.")
    # Lead ABC already has the score tempo. Use the same recording beat map
    # as the live editor. The worker reloads playback clocks when opening.
    sheet_read.clocks(base, session, use_midi=False)
    path = sm.edit_file(session, source, base["hash"])
    with sm.locked(path.parent):
        draft = json.loads(path.read_bytes()) if path.exists() else None
        model = sm.Score(sm.draft_data(base, draft))
        changed, skipped = apply(base, model, source.parent, text)
        if changed:
            sm.atomic(path, model.snapshot())
    return changed, skipped


def saved_view(session, source, base, model):
    """Show older saved lyrics in memory, without writing on project open."""
    if not source or source.name not in ("Lead sheet.abc", "Vocal lead sheet.abc"):
        return False
    path = session / "Vocal cues.lrc"
    if not path.is_file() or source not in sources(session):
        return False
    # A freshly transcribed performance can deliberately ignore an old edit.
    if source.stat().st_mtime_ns > path.stat().st_mtime_ns:
        return False
    text = path.read_text(encoding="utf-8-sig")
    changed, _ = apply(base, model, source.parent, text)
    return changed
