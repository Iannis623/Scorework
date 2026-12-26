"""Bring lead words from a saved rendition onto existing notes, on request."""

import json
import math
import re
from pathlib import Path

import sheet_model as sm
import word_edits as we


def edits(session, source):
    """Offer only takes whose words belong to this particular score."""
    path = Path(source)
    if path.name != "Vocal lead sheet.abc" or not we.BASE.fullmatch(path.parent.name):
        return
    for name in we.all_edits(session):
        try:
            meta = json.loads(
                we.by_name(session, name).with_suffix(".json").read_text()
            )
            if meta.get("base") != path.parent.name:
                continue
            changes = [
                p
                for p in meta.get("changes", [])
                if isinstance(p, dict)
                and isinstance(p.get("old"), str)
                and isinstance(p.get("new"), str)
                and isinstance(p.get("start"), (float, int))
                and math.isfinite(p["start"])
            ]
            if changes:
                yield name, changes
        except (OSError, ValueError, TypeError, AttributeError):
            continue


def words(score):
    """Group pieces across melismas and separate words that share an attack."""
    result = []
    carry = None
    for n in sorted(score["notes"], key=sm.note_order):
        if not n.get("lyric"):
            continue
        for match in re.finditer(r"\S+", n["lyric"]):
            if not we.clean(match[0]):
                continue
            if carry is None or carry["staff"] != n["staff"]:
                carry = dict(
                    time=sm.seconds(score, n["at"]),
                    staff=n["staff"],
                    key="",
                    fragments=[],
                )
                result.append(carry)
            carry["fragments"].append((n, match))
            carry["key"] += we.clean(match[0])
            if not match[0].endswith("-"):
                carry = None
    return result


def distribute(token, slots):
    """Keep the original note count. Let one vowel extend over spare notes."""
    if slots <= 1 or "'" in token or "’" in token:
        return [token]
    vowels = list(re.finditer("[aeiouy]+", token, re.I))
    if len(vowels) < 2:
        return [token]
    if (
        token.lower().endswith("e")
        and token[-2:-1].lower() not in ("l", "e")
        and vowels[-1][0].lower() == "e"
    ):
        vowels.pop()
    cuts = [(a.end() + b.start()) // 2 for a, b in zip(vowels, vowels[1:])][: slots - 1]
    return [token[a:b] + "-" for a, b in zip([0] + cuts, cuts)] + [
        token[cuts[-1] if cuts else 0 :]
    ]


def map_changes(score, notes, changes):
    """Only alter unambiguous, unchanged words near the actual sung cue.

    Use immutable source note IDs so an earlier pitch, articulation or time
    change survives. Never overwrite manual syllables or invent silent notes.
    """
    original = words(score)
    patches = {}
    reserved = set()
    count = 0
    for change in changes:
        old = [we.clean(token) for token in change["old"].split() if we.clean(token)]
        new = [token for token in change["new"].split() if we.clean(token)]
        if not old or len(new) != len(old):
            continue
        possible = []
        for i in range(len(original) - len(old) + 1):
            window = original[i : i + len(old)]
            distance = abs(window[0]["time"] - change["start"])
            if distance > 1.3 or [item["key"] for item in window] != old:
                continue
            if any(w["staff"] != window[0]["staff"] for w in window):
                continue
            possible.append((distance, i))
        possible.sort()
        if not possible or len(possible) > 1 and possible[1][0] - possible[0][0] < 0.16:
            continue
        index = possible[0][1]
        for j, token in enumerate(new, index):
            if j in reserved or we.clean(token) == original[j]["key"]:
                continue
            parts = original[j]["fragments"]
            if any(
                n["id"] not in notes or notes[n["id"]].get("lyric") != n["lyric"]
                for n, m in parts
            ):
                continue
            matches = list(we.TOKEN.finditer(token))
            if len(matches) != 1:
                continue
            new_word = matches[0][0]
            text = distribute(new_word, len(parts))
            ending = re.search(r"[,.?!]+$", token) or re.search(
                r"[,.?!]+$", parts[-1][1][0]
            )
            if ending:
                text[-1] += ending[0]
            for k, (n, m) in enumerate(parts):
                patches.setdefault(n["id"], []).append(
                    (m.start(), m.end(), text[k] if k < len(text) else "")
                )
            reserved.add(j)
            count += 1
    edits = {}
    for uid, diffs in patches.items():
        caption = notes[uid]["lyric"]
        for a, b, text in sorted(diffs, reverse=True):
            caption = caption[:a] + text + caption[b:]
        edits[uid] = " ".join(caption.split())
    return edits, count


def whole_word(score, uid):
    """Offer the complete word only if the clicked note is unambiguous."""
    found = [
        group
        for group in words(score)
        if any(n["id"] == uid for n, _ in group["fragments"])
    ]
    if len(found) == 1 and len(found[0]["fragments"]) > 1:
        return found[0]


def spell(group, value):
    """Spread a replacement over the same notes, preserving nearby words."""
    if not we.TOKEN.fullmatch(value):
        raise ValueError("Enter one word. Use Edit lyric for individual syllables.")
    parts = group["fragments"]
    labels = distribute(value, len(parts))
    ending = re.search(r"[,.?!]+$", parts[-1][1][0])
    if ending:
        labels[-1] += ending[0]
    by_note = {}
    for i, (n, match) in enumerate(parts):
        by_note.setdefault(n["id"], []).append(
            (match.start(), match.end(), labels[i] if i < len(labels) else "")
        )
    original = {n["id"]: n["lyric"] for n, m in parts}
    changes = {}
    for uid, diffs in by_note.items():
        caption = original[uid]
        for a, b, word in sorted(diffs, reverse=True):
            caption = caption[:a] + word + caption[b:]
        changes[uid] = " ".join(caption.split())
    return changes


def read_change(group, notes):
    """Read the new spelling at the original note IDs, even after a move."""
    result = []
    for source, match in group["fragments"]:
        note = notes.get(source["id"])
        if not note:
            return None
        before = source["lyric"]
        after = note.get("lyric", "")
        if not after and len(before.split()) == 1:
            continue
        slot = len(before[: match.start()].split())
        if len(before.split()) != len(after.split()):
            return None
        piece = after.split()[slot]
        if not re.fullmatch(we.TOKEN.pattern + r"(?:-|[,.!?]*)", piece):
            return None
        result.append(piece)
    if (
        not result
        or any(not v.endswith("-") for v in result[:-1])
        or result[-1].endswith("-")
    ):
        return None
    return "".join(v.rstrip("-,.!?") for v in result)


def pitch_steps(score, group, notes):
    """Convert vertical edits to semitones on the original word timeline."""
    events = []
    end = 0.0
    for before, _ in group["fragments"]:
        now = notes.get(before["id"])
        if not now or now["staff"] != before["staff"]:
            return []
        delta = sm.pitch(now["step"], now["alter"]) - sm.pitch(
            before["step"], before["alter"]
        )
        start = sm.seconds(score, before["at"])
        end = max(end, sm.seconds(score, before["at"] + before["dur"]))
        if events and events[-1][1] == delta:
            continue
        if events and start <= events[-1][0]:
            return []
        events.append((start, delta))
    if not any(n for _, n in events) or end <= events[-1][0]:
        return []
    return [[(t - events[0][0]) / (end - events[0][0]), n] for t, n in events]


def timing_change(score, group, notes):
    """Horizontal movement and outer length of a sung word, in milliseconds."""
    source = [n for n, _ in group["fragments"]]
    if not source or any(
        n["id"] not in notes or notes[n["id"]]["staff"] != n["staff"] for n in source
    ):
        return []
    dest = [notes[n["id"]] for n in source]
    if any(r["at"] < l["at"] for l, r in zip(dest, dest[1:])):
        raise ValueError("Keep the syllables in order before sending their timing.")

    def edges(items):
        return sm.seconds(score, min(n["at"] for n in items)), sm.seconds(
            score, max(n["at"] + n["dur"] for n in items)
        )

    a, b = edges(source)
    u, v = edges(dest)
    offset = round(1000 * (u - a))

    # Moving a note over a local tempo change should not ask the
    # singer for a fresh take unless its written duration changed.
    def span_ticks(items):
        return max(n["at"] + n["dur"] for n in items) - min(n["at"] for n in items)

    length = (
        0
        if span_ticks(source) == span_ticks(dest)
        else round(1000 * ((v - u) - (b - a)))
    )
    if not offset and not length:
        return []
    if abs(offset) > 250 or abs(length) > 400:
        raise ValueError(
            "Move the word by up to 250 ms and change its length by up to 400 ms. Use a smaller snap or send words and pitches only."
        )
    return [offset, length]


def to_vocals(score, notes, take, *, include_pitch=False, include_timing=False):
    """Prepare a timed lyric draft for review. No audio or cue files are written.

    Words can be missing on the printed staff when there were too few notes.
    Require both a matching sequence and the local time at the source note.
    Time changes require an explicit request to send phrasing.
    """
    from difflib import SequenceMatcher

    items = words(score)
    aligned = json.loads((take / "Words.json").read_text())
    lines = (take / "Lyrics.lrc").read_text(encoding="utf-8-sig").splitlines(keepends=True)
    by_line = {}
    for i, word in enumerate(aligned):
        by_line.setdefault(word["line"], []).append(i)
    matcher = SequenceMatcher(
        None,
        [w["key"] for w in items],
        [we.clean(w["word"]) for w in aligned],
        autojunk=False,
    )
    mapping = {
        i + k: j + k
        for i, j, length in matcher.get_matching_blocks()
        for k in range(length)
    }
    updates = {}
    melody = []
    skipped = 0
    for i, group in enumerate(items):
        pitch = pitch_steps(score, group, notes) if include_pitch else []
        timing = timing_change(score, group, notes) if include_timing else []
        spelling_changed = any(
            n["id"] in notes and n.get("lyric") != notes[n["id"]].get("lyric")
            for n, m in group["fragments"]
        )
        if not pitch and not timing and not spelling_changed:
            continue
        new = read_change(group, notes) if spelling_changed else group["key"]
        if not pitch and not timing and new and we.clean(new) == group["key"]:
            continue
        j = mapping.get(i)
        if j is None or not new:
            skipped += 1
            continue
        at = aligned[j]
        number = at["line"]
        if (
            at.get("backing")
            or abs(group["time"] - at["start"]) > 1.3
            or not isinstance(number, int)
            or not 0 <= number < len(lines)
        ):
            skipped += 1
            continue
        row = we.TIMED.match(lines[number])
        if not row or row[2].strip().startswith("("):
            skipped += 1
            continue
        positions = [
            m
            for m in re.finditer(r"\S+", lines[number][row.start(2) :])
            if we.clean(m[0])
        ]
        indices = by_line[number]
        if [we.clean(m[0]) for m in positions] != [
            we.clean(aligned[idx]["word"]) for idx in indices
        ]:
            skipped += 1
            continue
        slot = positions[indices.index(j)]
        tokens = list(we.TOKEN.finditer(slot[0]))
        if len(tokens) != 1:
            skipped += 1
            continue
        offset = row.start(2) + slot.start()
        token = tokens[0]
        if pitch or timing:
            minute, second = row[1].strip()[1:-1].split(":")
            melody.append(
                dict(
                    cue=60 * int(minute) + float(second),
                    index=indices.index(j),
                    token=token[0],
                    steps=pitch,
                    **({"rhythm_ms": timing} if timing else {}),
                )
            )
            if we.clean(new) == group["key"]:
                updates.setdefault(number, [])
                continue
        updates.setdefault(number, []).append(
            (offset + token.start(), offset + token.end(), new)
        )
    if not updates:
        if include_timing:
            raise ValueError(
                "Move a sung note, change its length or edit an existing lead word first."
            )
        if include_pitch:
            raise ValueError(
                "Move an existing lyric note up or down, or change its word first."
            )
        raise ValueError(
            "No matching word changes. Right-click a lyric note to change an existing lead word first."
        )
    for i, changes in updates.items():
        for start, end, value in sorted(changes, reverse=True):
            lines[i] = lines[i][:start] + value + lines[i][end:]
    result = "".join(lines), min(updates), sum(map(len, updates.values())), skipped
    if include_pitch or include_timing:
        return (*result, melody)
    return result
