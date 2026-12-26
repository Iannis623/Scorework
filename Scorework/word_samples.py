"""Named local vocal recordings and their assignments to lyric occurrences.

The take ID is the digest of immutable metadata and stereo PCM. A lyric
uses a reference to a take. 'Auto' is always the absence of that reference.
This module is shared by the Qt editor and the offline render process.
"""

from pathlib import Path
import hashlib
import io
import json
import math
import os
import re
from statistics import median
import tempfile
import wave

import word_edits as we

RATE = 44100
MAX_SEC = 8
MIN_SEC = 0.1
TAKE = re.compile(r"[a-f0-9]{32}")
MODES = {"guide": "Pronunciation", "voice": "Use voice"}
STYLES = {"auto": "As recorded", "short": "Short", "held": "Held", "scream": "Scream"}
ORIGINS = {
    "mic": "Microphone",
    "file": "Audio file",
    "isolated": "Isolated singer",
    "generated": "Generated vocals",
    "tts": "Qwen speech",
}
LANGUAGES = (
    "Auto",
    "English",
    "Chinese",
    "French",
    "German",
    "Italian",
    "Japanese",
    "Korean",
    "Portuguese",
    "Russian",
    "Spanish",
)


def folder(root):
    path = Path(root) / "Word takes"
    if path.is_symlink():
        raise ValueError("Choose a local recording folder inside this song.")
    return path


def location(root, uid):
    if not isinstance(uid, str) or not TAKE.fullmatch(uid):
        raise ValueError("Choose a saved recording or Auto.")
    path = folder(root) / uid
    if path.is_symlink():
        raise ValueError("This recording needs to be stored inside the song folder.")
    return path


def assignment(cut):
    link = cut.get("sample")
    if link is None:
        return None
    if (
        not isinstance(link, dict)
        or not isinstance(link.get("id"), str)
        or not TAKE.fullmatch(link["id"])
        or not isinstance(link.get("mode"), str)
        or link["mode"] not in MODES
    ):
        raise ValueError("Select an available recording or Auto for this word.")
    answer = {"id": link["id"], "mode": link["mode"]}
    if "window" in link:
        window = link["window"]
        if (
            not isinstance(window, (list, tuple))
            or len(window) != 2
            or any(type(n) is not int or n < 0 for n in window)
            or not round(RATE * MIN_SEC) <= window[1] - window[0] <= RATE * MAX_SEC
        ):
            raise ValueError("Check both word boundaries before swapping.")
        answer["window"] = tuple(window)
    return answer


def key(p):
    return (
        int(p["phrase"]),
        int(p["first"]),
        int(p["last"]),
        tuple(we.clean(w) for w in we.TOKEN.findall(p["new"])),
    )


def index(p):
    return int(p["phrase"]), int(p["first"]), int(p["last"])


def label(p):
    return " ".join(we.TOKEN.findall(p["new"]))


def spelling(p):
    return " ".join(we.TOKEN.findall(p["old"]))


def matching_takes(sources, targets, phrases, text):
    """Find an existing word or consecutive phrase for the song picker.

    Rank exact matches by how little stretching and pitching they would
    require. Suggestions never assign a value or alter an original slot.
    """
    words = tuple(we.clean(w) for w in we.TOKEN.findall(text))
    count = len(words)
    if not targets or not 1 <= count <= 32:
        return []

    def pitch(item):
        i = item["phrase"]
        if not 0 <= i < len(phrases):
            return None
        q = phrases[i]
        # Older arrangements may have words and durations only.
        values = [
            z for t, z in zip(q.get("times") or (), q.get("pitches") or ())
            if isinstance(t, (int, float)) and isinstance(z, (int, float))
            and 0 < z < 128 and item["start"] <= q["start"] + t < item["end"]
        ]
        return median(values) if values else None

    def length(item):
        return max(0.01, item["end"] - item["start"])

    duration = median(length(t) for t in targets)
    notes = [v for t in targets if (v := pitch(t)) is not None]
    target = median(notes) if notes else None

    def cost(item):
        stretch = abs(math.log2(length(item) / duration))
        note = pitch(item)
        steps = min(12, abs(note - target)) if note is not None and target is not None else 0
        return stretch + steps * 0.045

    spans = []
    for i, first in enumerate(sources):
        if we.clean(first["old"]) != words[0]:
            continue
        group = sources[i : i + count]
        if len(group) < count or any(
            p["phrase"] != first["phrase"] or we.clean(p["old"]) != token
            or (j and group[j - 1]["last"] != p["first"])
            for j, (p, token) in enumerate(zip(group, words))
        ):
            continue
        last = group[-1]
        if last["end"] - first["start"] > MAX_SEC:
            continue
        if count == 1:
            spans.append(first)
        else:
            lyric = " ".join(spelling(p) for p in group)
            spans.append(dict(first, last=last["last"], end=last["end"], old=lyric, new=lyric))
    return sorted(spans, key=cost)


def recording(entry, mode=None):
    return assignment({"sample": {"id": entry["id"], "mode": mode or entry["mode"]}})


def swapped(entry, original):
    """Keep the original slot, including its refined onset, on this placement only."""
    at = round(original["source_start"] * RATE)
    link = dict(recording(entry, "voice"), window=(at, at + original["frames"]))
    return assignment({"sample": link})


def bind(p, link):
    p["sample"] = link
    if "window" not in link:
        return
    a, b = link["window"]
    if abs(a / RATE - p["start"]) > 1.55 or abs(b / RATE - p["end"]) > 2.8:
        raise ValueError(
            "The swap refers to a different lyric position. Select both words again."
        )
    p.update(start=a / RATE, end=b / RATE, timing="swap")


def assigned(p):
    """A spelling can change the sung sound without changing the printed word."""
    return bool(p.get("sample") or (not p.get("pitch_only") and p.get("pronounce")))


def sources(p):
    """Copy only user choices, leaving measured timing and audio checks behind."""
    import word_phones

    fields = {}
    link = assignment(p)
    if link:
        fields["sample"] = link
        if link["mode"] == "voice":
            return fields
    if p.get("pronounce") and not p.get("pitch_only"):
        phones = word_phones.manual(p["pronounce"])
        if phones and we.diction(p) != "en":
            raise ValueError("Choose English to use a dictionary sound.")
        if p["pronounce"].strip():
            fields["pronounce"] = p["pronounce"].strip()
            if we.diction(p) != "en":
                fields["diction"] = we.diction(p)
    return fields


def annotate(patches, phrases, samples):
    """Add unchanged words explicitly given a sound, preserving other edits."""
    if not samples:
        return
    planned = {index(p): p for p in patches}
    for v in samples:
        settings = sources(v)
        link = settings.pop("sample", None)
        if not link and not settings:
            continue
        i, j, k = index(v)
        if not 0 <= i < len(phrases) or phrases[i].get("response"):
            raise ValueError("Choose a lead vocal for this pronunciation.")
        if (i, j, k) in planned:
            p = planned[i, j, k]
            if key(p) == key(v):
                p.update(settings)
                if link:
                    bind(p, link)
            continue
        q = phrases[i]
        if not 0 <= j < k <= len(q["units"]):
            raise ValueError("That lyric position is no longer available.")
        old = " ".join(w for w, n in q["units"][j:k])
        if key(v)[3] != key(dict(v, new=old))[3]:
            continue
        # The user may have retyped the line or merged this slot with
        # another word since assigning the recording.
        if any(m == i and j < b and a < k for m, a, b in planned):
            continue
        start = q["start"] + sum(n for w, n in q["units"][:j]) * 512 / RATE
        stop = start + sum(n for w, n in q["units"][j:k]) * 512 / RATE
        p = dict(
            phrase=i,
            first=j,
            last=k,
            old=old,
            new=old,
            start=round(start, 6),
            end=round(stop, 6),
            **settings,
        )
        if link:
            bind(p, link)
        planned[i, j, k] = p
        patches.append(p)


def tokens(text):
    return [s for s in re.finditer(r"\S+", text) if we.TOKEN.search(s.group())]


def slots(before, after, phrases, changes=None):
    """Show each lead word once, grouping insertions by the same rules as rendering."""
    if changes is None:
        changes = we.plans(before, after, phrases, True, allow_empty=True)
    by_line = {}
    for p in changes:
        if p.get("pitch_only"):
            continue
        by_line.setdefault(p["phrase"], {})[p["first"]] = p
    times = {}
    for i, q in enumerate(phrases):
        if not q.get("response") and q.get("units"):
            times.setdefault(round(q["start"] * 100), i)
    result = []
    for row, line in enumerate(after.splitlines()):
        m = we.TIMED.match(line)
        if not m or (m[2].startswith("(") and m[2].rstrip().endswith(")")):
            continue
        mm, ss = m[1].strip()[1:-1].split(":")
        stamp = round((float(mm) * 60 + float(ss)) * 100)
        pi = next((times[j] for j in (stamp, stamp - 1, stamp + 1) if j in times), None)
        if pi is None:
            continue
        q = phrases[pi]
        targets = tokens(m[2])
        t = q["start"]
        j = 0
        pos = 0
        while j < len(q["units"]):
            p = by_line.get(pi, {}).get(j)
            word, d = q["units"][j]
            k = p["last"] if p else j + 1
            right = t + sum(n for w, n in q["units"][j:k]) * 512 / RATE
            if not we.TOKEN.search(word) and not p:
                t = right
                j = k
                continue
            end = pos + (len(tokens(p["new"])) if p else 1)
            if pos >= end or end > len(targets):
                raise ValueError("Check the lead words on line " + str(row + 1) + ".")
            part = m[2][targets[pos].start() : targets[end - 1].end()]
            if tuple(map(we.clean, we.TOKEN.findall(part))) != tuple(
                map(we.clean, we.TOKEN.findall(p["new"] if p else word))
            ):
                raise ValueError("Start this line from the latest generated lyrics.")
            start_text = (
                m.start(2)
                + targets[pos].start()
                + we.TOKEN.search(targets[pos].group()).start()
            )
            stop_text = (
                m.start(2)
                + targets[end - 1].start()
                + list(we.TOKEN.finditer(targets[end - 1].group()))[-1].end()
            )
            result.append(
                dict(
                    phrase=pi,
                    first=j,
                    last=k,
                    old=p["old"] if p else word,
                    new=part,
                    start=round(t, 6),
                    end=round(right, 6),
                    row=row,
                    left=start_text,
                    right=stop_text,
                    line=m[2].strip(),
                    initial=line[start_text:stop_text],
                )
            )
            j = k
            pos = end
            t = right
        if pos != len(targets):
            raise ValueError("Check the end of line " + str(row + 1) + ".")
    return result


def revise(text, rows):
    """Apply text operations from right to left, retaining source punctuation."""
    lines = text.splitlines(keepends=True)
    for p in reversed(rows):
        if p.get("replacement") is None:
            continue
        value = p["replacement"].strip()
        if (
            not we.TOKEN.search(value)
            or len(value) > 120
            or any(c in value for c in "\r\n[]")
        ):
            raise ValueError("Enter a short word or phrase without timestamps.")
        line = lines[p["row"]]
        a, b = p["left"], p["right"]
        if line[a:b] != p["initial"]:
            raise ValueError("Reopen the word list after editing your text.")
        lines[p["row"]] = line[:a] + value + line[b:]
    return "".join(lines)


def mappings(cuts):
    return [
        {
            **{k: p[k] for k in ("phrase", "first", "last", "old", "new")},
            **settings,
        }
        for p in cuts
        if assigned(p) and (settings := sources(p))
    ]


def encode(meta):
    return json.dumps(
        meta, sort_keys=True, ensure_ascii=False, allow_nan=False
    ).encode()


def wav(data, *, rate=RATE):
    raw = io.BytesIO()
    with wave.open(raw, "wb") as stream:
        stream.setnchannels(2)
        stream.setsampwidth(2)
        stream.setframerate(rate)
        stream.writeframes(data)
    return raw.getvalue()


def validate(meta):
    if not (
        isinstance(meta, dict)
        and meta.get("version") == 1
        and meta.get("origin") in ORIGINS
        and meta.get("style") in STYLES
        and meta.get("mode") in MODES
        and all(
            isinstance(meta.get(k), str)
            and 1 <= len(meta[k]) <= 120
            and meta[k].isprintable()
            for k in ("name", "word")
        )
        and type(meta.get("frames")) is int
        and int(MIN_SEC * RATE) <= meta["frames"] <= MAX_SEC * RATE
    ):
        raise ValueError("This word recording is invalid. Record or import it again.")
    if meta.get("source_start") is not None and not (
        math.isfinite(meta["source_start"]) and meta["source_start"] >= 0
    ):
        raise ValueError("Choose a valid source time.")
    return meta


def save(root, meta, pcm):
    """Publish only a complete named stereo recording and its analysis."""
    out = folder(root)
    out.mkdir(mode=0o700, parents=True, exist_ok=True)
    meta = validate(dict(meta, version=1, frames=len(pcm) // 4))
    if "id" in meta or len(pcm) % 4:
        raise ValueError("Check the selected audio.")
    packed = encode(meta)
    if len(packed) > 32768:
        raise ValueError("The recording details are too long.")
    data = wav(pcm)
    uid = hashlib.sha256(packed + data).hexdigest()[:32]
    path = location(root, uid)
    if not path.exists():
        with tempfile.TemporaryDirectory(dir=out, prefix=".saving-") as tmp:
            stage = Path(tmp)
            (stage / "take.json").write_bytes(packed)
            (stage / "voice.wav").write_bytes(data)
            try:
                stage.rename(path)
            except OSError:
                if not path.is_dir():
                    raise
    return load(root, uid, full=True)[0]


def load(root, uid, *, full=False):
    path = location(root, uid)
    try:
        index = path / "take.json"
        audio = path / "voice.wav"
        if (
            index.is_symlink()
            or audio.is_symlink()
            or not index.is_file()
            or not audio.is_file()
            or index.stat().st_size > 32768
            or audio.stat().st_size > 4 * RATE * MAX_SEC + 256
        ):
            raise ValueError(
                "Missing or incomplete recording. Reassign the word or choose Auto."
            )
        packed = index.read_bytes()
        meta = validate(json.loads(packed))
        if "id" in meta:
            raise ValueError("Check the word recording metadata.")
        meta["id"] = uid
        if not full:
            return meta
        data = audio.read_bytes()
        if hashlib.sha256(packed + data).hexdigest()[:32] != uid:
            raise ValueError(
                "Recording changed on disk. Import it again or choose Auto."
            )
        with wave.open(io.BytesIO(data), "rb") as f:
            if (
                f.getnframes() != meta["frames"]
                or f.getnchannels() != 2
                or f.getframerate() != RATE
                or f.getsampwidth() != 2
            ):
                raise ValueError("This recording needs stereo audio at 44.1 kHz.")
            pcm = f.readframes(meta["frames"])
            if len(pcm) != 4 * meta["frames"]:
                raise ValueError("The recording is incomplete.")
        return meta, pcm
    except (OSError, wave.Error, EOFError) as err:
        raise ValueError(
            "This recording is unavailable. Reassign the word or choose Auto."
        ) from err


def library(root):
    out = folder(root)
    entries = []
    if out.is_dir():
        for path in out.iterdir():
            if TAKE.fullmatch(path.name):
                try:
                    entries.append((path.stat().st_mtime_ns, load(root, path.name)))
                except (ValueError, OSError, TypeError, KeyError):
                    continue
    return [v for _, v in sorted(entries, key=lambda pair: pair[0], reverse=True)]


def draft(root, base, text, cuts):
    """Keep local assignments without a render. Bind to the generated take."""
    out = folder(root)
    out.mkdir(mode=0o700, parents=True, exist_ok=True)
    if not we.BASE.fullmatch(base):
        raise ValueError("Choose a generated take.")
    data = encode(dict(version=1, base=base, text=text, assignments=mappings(cuts)))
    if len(data) > 524288:
        raise ValueError("This word draft is too large.")
    with tempfile.TemporaryDirectory(dir=out, prefix=".draft-") as tmp:
        path = Path(tmp) / "mapping"
        path.write_bytes(data)
        os.replace(path, out / (base + " - Word draft.json"))


def read_draft(root, base):
    if not we.BASE.fullmatch(base):
        return None
    path = folder(root) / (base + " - Word draft.json")
    if path.is_file() and not path.is_symlink() and path.stat().st_size <= 524288:
        data = json.loads(path.read_bytes())
        if (
            isinstance(data, dict)
            and data.get("base") == base
            and data.get("version") == 1
            and isinstance(data.get("text"), str)
            and isinstance(data.get("assignments"), list)
        ):
            return data["text"], mappings(data["assignments"])
    return None
