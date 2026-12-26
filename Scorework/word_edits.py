"""Plan lead-only edits without importing audio or ML libraries into Qt."""

import difflib
import json
from pathlib import Path
import re
import unicodedata
from vocal_activity import TECHNIQUES

TOKEN = re.compile(r"[^\W_]+(?:[’'][^\W_]+)*")
TIMED = re.compile(r"^(\s*\[\d+:\d+(?:\.\d+)?\]\s*)(.*)$")
EDIT = re.compile(r"Lyric edit (\d{3,})")
BASE = re.compile(r"Generated(?: \(\d+\))?")
# Fixed performances make a chosen take reproducible across preview and export.
# The first one keeps the original voice cache compatible with earlier edits.
TAKES = (55, 92, 173, 364)
BALANCES = {"raw": "As sung", "smooth": "Smooth", "music": "More band"}
# Signed tenths of a decibel. Width is the percentage change in the sides.
FINE_LIMITS = {
    "level": (-120, 60),
    "body": (-60, 60),
    "brightness": (-60, 60),
    "consonants": (-90, 60),
    "width": (-100, 60),
}
VOICINGS = {
    "auto": "Auto blend",
    "front": "Lead forward",
    "harmony": "Full harmonies",
    "plain": "Light backing",
    "clear": "Clear consonants",
    "shout": "Shouted",
    **TECHNIQUES,
}
GUIDES = {
    "auto": "Auto guide",
    "phrase": "Line guide",
    "word": "Word guide",
    "infill": "Context guide",
    "contour": "Pitch guide",
    "ensemble": "Ensemble guide",
    "octaves": "Octave guide",
    "notes": "Note guide",
    "hold": "Hold last syllable",
}
NOTE_GUIDES = ("notes", "hold")
DICTION = {
    "en": "English",
    "nl": "Dutch",
    "fr": "French",
    "de": "German",
    "el": "Greek",
    "it": "Italian",
    "pl": "Polish",
    "pt": "Portuguese",
    "ru": "Russian",
    "es": "Spanish",
    "sv": "Swedish",
    "tr": "Turkish",
}


def diction(patch):
    lang = patch.get("diction", "en")
    if not isinstance(lang, str) or lang not in DICTION:
        raise ValueError("Choose a pronunciation language from the list.")
    return lang


def check_english(patch):
    """Keep the English word test away from other writing systems and numbers."""
    return (
        not patch.get("pitch_only")
        and diction(patch) == "en"
        and all(
            re.fullmatch(r"[a-zA-Z'’]+", token)
            for token in TOKEN.findall(patch.get("new", ""))
        )
    )


def requires_phrase_voice(method):
    return method not in (None, "", "auto", *NOTE_GUIDES)


def has_phrase_voice(assets):
    import model_store

    return model_store.ready(Path(assets).parent.parent, "guide")


def guide(patch):
    value = patch.get("guide", "auto")
    if not isinstance(value, str) or value not in GUIDES:
        raise ValueError("Choose an available vocal guide.")
    return value


def voicing(patch):
    value = patch.get("voicing", "auto")
    if not isinstance(value, str) or value not in VOICINGS:
        raise ValueError("Choose an available vocal blend.")
    return value


def delivery(patch):
    """Choose one performance per occurrence, independently of its spelling."""
    if patch.get("pitch_only") or (patch.get("sample") or {}).get("mode") == "voice":
        return ""
    blend = voicing(patch)
    if blend in TECHNIQUES:
        return blend
    if blend == "auto" and guide(patch) in ("auto", *NOTE_GUIDES):
        kind = patch.get("detected_delivery")
        if kind in TECHNIQUES:
            return kind
    return ""


def delivery_label(patch):
    kind = delivery(patch)
    if kind:
        prefix = "Auto · " if voicing(patch) == "auto" else ""
        return prefix + TECHNIQUES[kind]
    return ""


def balance(patch):
    value = patch.get("mix_balance", "smooth")
    if not isinstance(value, str) or value not in BALANCES:
        raise ValueError("Choose a mix balance for the word.")
    return value


def fine(patch):
    """Canonical settings, with an empty map for the untouched automatic mix."""
    data = patch.get("vocal_controls", {})
    if not isinstance(data, dict) or set(data).difference(FINE_LIMITS):
        raise ValueError("Check the controls for this word.")
    result = {}
    for key, (low, high) in FINE_LIMITS.items():
        value = data.get(key, 0)
        if type(value) is not int or not low <= value <= high:
            raise ValueError(f"Check the {key} setting for this word.")
        if value:
            result[key] = value
    return result


def fine_summary(patch):
    settings = fine(patch)
    if not settings:
        return ""
    labels = [
        (
            f"Width {100 + value}%"
            if key == "width"
            else f"{key.title()} {value / 10:+.1f} dB"
        )
        for key, value in settings.items()
    ]
    amount = patch.get("control_fit", {}).get("amount", 1.0)
    if amount < 0.995:
        labels.append(f"Peak protection used {amount:.0%} of the change")
    return "   ·   ".join(labels)


def take_number(patch):
    value = patch.get("take", 1)
    if type(value) is not int or not 1 <= value <= len(TAKES):
        raise ValueError("Choose an available vocal take.")
    return value


def clean(token):
    return (
        "".join(TOKEN.findall(unicodedata.normalize("NFC", token)))
        .replace("’", "'")
        .casefold()
    )


def rhythm(cut):
    """Requested offset and duration change, both in milliseconds."""
    value = cut.get("rhythm_ms", [0, 0])
    if (
        not isinstance(value, (list, tuple))
        or len(value) != 2
        or any(type(t) is not int for t in value)
        or abs(value[0]) > 250
        or abs(value[1]) > 400
    ):
        raise ValueError(
            "Shift a word by at most 250 ms and change its length by at most 400 ms."
        )
    return list(value)


VOICE_RATE = 44100
VOICE_MARGIN = round(0.58 * VOICE_RATE)


def vocal_span(cut, previous, following, frames):
    a, b = [round(VOICE_RATE * cut[k]) for k in ("start", "end")]
    if not 0 <= previous <= a < b <= following <= frames:
        raise ValueError(
            "The selected word overlaps another change. Review its cut first."
        )
    lo, hi = max(previous, a - VOICE_MARGIN), min(following, b + VOICE_MARGIN)
    offset, duration = rhythm(cut)

    def step(amount, space):
        cap = int(max(0, space - 0.038 * VOICE_RATE) * 0.35)
        return min(cap, max(-cap, round(VOICE_RATE * amount / 1000)))

    left = step(offset, a - lo)
    right = step(offset + duration, hi - b)
    if duration == 0:
        left = right = min((left, right), key=abs)
    else:
        # Keep both the word and its neighbours intelligible. Limit the
        # stretch while retaining the balance of a centred adjustment.
        excess = right - left
        cap = int((0.6 if excess > 0 else 0.30) * (b - a))
        if abs(excess) > cap:
            scale = cap / abs(excess)
            left, right = round(left * scale), round(right * scale)
    if not left and not right:
        raise ValueError(
            "There is no room to move this word. Use a smaller group or reset Phrasing."
        )
    return lo, hi, a, b, a + left, b + right


def vocal_bounds(cut, previous, following):
    """Share a gap with neighbouring edits and reserve their natural release."""
    low, high = 0, None
    if previous:
        end = round(VOICE_RATE * previous["end"])
        gap = round(VOICE_RATE * cut["start"]) - end
        low = end + (
            gap // 2
            if any(rhythm(previous))
            else round(
                min(0.304, max(0.0, cut["start"] - previous["end"] - 0.065))
                * VOICE_RATE
            )
        )
    if following:
        high = round(VOICE_RATE * following["start"])
        if any(rhythm(following)):
            high = (round(VOICE_RATE * cut["end"]) + high) // 2
    return low, high


def clip_window(cuts, selected):
    """Include adjacent replacements on this line or in its audible context.

    Grow a contiguous block, closest first. Never follow a long chain of
    edits to the end of the song. Return a half-open range of cut indices.
    """
    current = cuts[selected]
    left, right = selected, selected + 1
    while right - left < 6:
        choices = []
        for i in (left - 1, right):
            if not 0 <= i < len(cuts):
                continue
            other = cuts[i]
            gap = max(
                0.0, other["start"] - current["end"], current["start"] - other["end"]
            )
            if gap > 1.65 and other.get("phrase") != current["phrase"]:
                continue
            lo, hi = min(i, left), max(i + 1, right)
            if cuts[hi - 1]["end"] - cuts[lo]["start"] <= 8.0:
                choices.append((gap, lo, hi))
        if not choices:
            break
        _, left, right = min(choices)
    return left, right


def phrasing_plan(cuts, frames, neighbors=None):
    """Decide all room limits up front, so a solo preview uses the same cut."""
    if neighbors is not None and (not cuts or len(neighbors) != 2):
        raise ValueError("Check the surrounding cuts for this word.")
    slots = {}
    for i, cut in enumerate(cuts):
        if not any(rhythm(cut)):
            continue
        outside = neighbors if neighbors is not None else (None, None)
        before = cuts[i - 1] if i else outside[0]
        after = cuts[i + 1] if i + 1 < len(cuts) else outside[1]
        low, high = vocal_bounds(cut, before, after)
        slots[i] = vocal_span(cut, low, frames if high is None else high, frames)
    return slots


def audible_span(cut):
    if cut.get("sung_span"):
        start, end = cut["sung_span"]
        return float(start), float(end)
    return float(cut["start"]), float(cut["end"])


def minimum_ms(text):
    """Make the dialog and the 512-sample singing worker agree on short cuts."""
    if text.strip().startswith("[") and text.strip().endswith("]"):
        # A dictionary selection is one word, even if it has many sounds.
        return (9 * 5120 + 440) // 441
    frames = max(9, 7 * len(TOKEN.findall(text)))
    return max(100, (frames * 5120 + 440) // 441)


def _lead_matches(text, old):
    """Share exact, non-overlapping lead matches between the editor and renderer."""
    search = [clean(w) for w in TOKEN.findall(unicodedata.normalize("NFC", old))]
    if not search:
        return
    hits = []
    group = pos = 0
    for i, line in enumerate(text.splitlines(keepends=True)):
        m = TIMED.match(line)
        if (
            m
            and m[2].strip()
            and not (m[2].strip().startswith("(") and m[2].strip().endswith(")"))
        ):
            hits.extend(
                (group, i, pos + v.start(), pos + v.end(), clean(v[0]))
                for v in TOKEN.finditer(line, m.start(2))
            )
        else:
            group += 1
        pos += len(line)
    length = len(search)
    i = 0
    while i + length <= len(hits):
        window = hits[i : i + length]
        if window[0][0] != window[-1][0] or [v[-1] for v in window] != search:
            i += 1
            continue
        yield window
        i += length


def lead_matches(text, old):
    """Character ranges of lead phrases, in document order."""
    return [(window[0][2], window[-1][3]) for window in _lead_matches(text, old)]


def substitute(text, old, new, first=False, *, occurrence=None):
    """Allow a phrase to straddle a line break for one-to-one replacements.

    Preserve punctuation, time tags, capitalization of untouched tokens
    and parenthesized responses. Longer swaps stay inside one line.
    """
    new = unicodedata.normalize("NFC", new)
    replace = TOKEN.findall(new)
    if not TOKEN.search(old) or not replace:
        raise ValueError("Enter both the words to find and the replacement.")
    if any(w not in " \t" for w in TOKEN.sub("", new)):
        raise ValueError(
            "Enter words separated by spaces. Edit punctuation in the lyrics."
        )
    edits = []
    count = 0
    for index, window in enumerate(_lead_matches(text, old)):
        if occurrence is not None and occurrence != index:
            continue
        if len(window) == len(replace):
            edits.extend(
                (a, b, word)
                for (_, _, a, b, token), word in zip(window, replace)
                if token != clean(word)
            )
        else:
            if window[0][1] != window[-1][1]:
                raise ValueError(
                    "This phrase spans two lines. Keep the same word count or edit the two lines in place."
                )
            edits.append((window[0][2], window[-1][3], " ".join(replace)))
        count += 1
        if first or occurrence is not None:
            break
    for a, b, word in reversed(edits):
        text = text[:a] + word + text[b:]
    return text, count


def plans(
    before, after, phrases, narrow=True, melody=None, *, samples=None, allow_empty=False
):
    """Map new words to the smallest usable intervals on the current take."""

    def rows(lrc):
        result = []
        for line in lrc.splitlines():
            if not line.strip() or re.match(r"^\[[a-z]+:", line.strip(), re.I):
                continue
            m = TIMED.match(line)
            if not m:
                raise ValueError("Keep the timed lines from Latest take.")
            minute, second = m[1].strip()[1:-1].split(":")
            raw = m[2].strip()
            result.append(
                (
                    60 * int(minute) + float(second),
                    raw,
                    raw.startswith("(") and raw.endswith(")"),
                )
            )
        return result

    old = rows(before)
    new = rows(after)
    if len(old) != len(new):
        raise ValueError("Keep the same cue lines and timestamps as Latest take.")
    patches = []
    for (time, line, back), (check, change, resp) in zip(old, new):
        if time != check or back != resp:
            raise ValueError(
                "Keep the cue times and response markers from Latest take."
            )
        if line == change:
            continue
        if back:
            raise ValueError("Use Save lyrics and Generate music to edit backing responses.")
        i = next(
            (
                k
                for k, q in enumerate(phrases)
                if not q.get("response") and abs(q["start"] - time) < 0.012
            ),
            None,
        )
        if i is None:
            raise ValueError("No matching melody. Start from Latest take.")
        q = phrases[i]
        units = q["units"]
        prev = [clean(w) for w, d in units]
        target = [w for w in change.split() if TOKEN.search(w)]
        keys = list(map(clean, target))
        if not target:
            raise ValueError("Keep at least one lead word on each line.")
        if keys == prev:
            continue
        if narrow and len(prev) == len(keys):
            regions = [
                (j, j + 1, j, j + 1)
                for j, (a, b) in enumerate(zip(prev, keys))
                if a != b
            ]
        elif narrow:
            ops = difflib.SequenceMatcher(
                None, prev, keys, autojunk=False
            ).get_opcodes()
            regions = []
            for kind, a, b, c, d in ops:
                if kind == "equal":
                    continue
                # A word inserted into silence or deleted completely needs
                # a neighbouring anchor. Re-sing only that local group.
                if a == b or c == d:
                    if a and c:
                        a -= 1
                        c -= 1
                    elif b < len(units) and d < len(keys):
                        b += 1
                        d += 1
                if regions and (regions[-1][1] > a or regions[-1][3] > c):
                    a, _, c, _ = regions.pop()
                regions.append((a, b, c, d))
        else:
            regions = [(0, len(units), 0, len(target))]
        edges = [q["start"]]
        for w, n in units:
            edges.append(edges[-1] + n * 512 / 44100)
        for a, b, c, d in regions:
            if a >= b or c >= d:
                raise ValueError(
                    "That change needs more space. Select the entire line."
                )
            patches.append(
                dict(
                    phrase=i,
                    first=a,
                    last=b,
                    old=" ".join(w for w, n in units[a:b]),
                    new=" ".join(target[c:d]),
                    start=round(edges[a], 6),
                    end=round(edges[b], 6),
                )
            )
    if samples:
        import word_samples

        word_samples.annotate(patches, phrases, samples)
    if melody:
        attach_melody(patches, phrases, melody)
    if not patches and not allow_empty:
        raise ValueError("Change at least one lead word in the latest take.")
    return sorted(patches, key=lambda p: p["start"])


def locate_edit(lrc, phrases, changes, index):
    """Return a line and Python character range for the selected lead edit."""
    focus = changes[index]
    time = phrases[focus["phrase"]]["start"]
    first = focus["first"]
    for edit in changes:
        if (
            edit["phrase"] == focus["phrase"]
            and edit["last"] <= focus["first"]
            and not edit.get("pitch_only")
        ):
            first += len(edit["new"].split()) - (edit["last"] - edit["first"])
    wanted = focus["new"].split()
    for i, line in enumerate(lrc.splitlines()):
        m = TIMED.match(line)
        if not m or (m[2].startswith("(") and m[2].rstrip().endswith(")")):
            continue
        minutes, seconds = m[1].strip()[1:-1].split(":")
        if abs(60 * int(minutes) + float(seconds) - time) >= 0.012:
            continue
        tokens = [part for part in re.finditer(r"\S+", m[2]) if TOKEN.search(part[0])]
        span = tokens[first : first + len(wanted)]
        if not span or [part[0] for part in span] != wanted:
            return i, m.start(2), m.start(2)
        lo = span[0].start() + TOKEN.search(span[0][0]).start()
        hi = span[-1].start() + list(TOKEN.finditer(span[-1][0]))[-1].end()
        return i, m.start(2) + lo, m.start(2) + hi
    return None


def attach_melody(patches, phrases, melody):
    """Anchor a pitch change to a word on the unmodified take.

    Never guess which note to change after the user replaces a whole group
    of words. A replacement within the one selected slot can be sung first.
    """
    seen = set()
    for edit in melody:
        stamp, word = edit["cue"], edit["index"]
        rows = [
            i
            for i, q in enumerate(phrases)
            if not q.get("response") and abs(q["start"] - stamp) < 0.012
        ]
        if len(rows) != 1 or type(word) is not int:
            raise ValueError(
                "This melody belongs to a different take. Reopen the current vocal sheet."
            )
        i = rows[0]
        q = phrases[i]
        units = q["units"]
        if (
            not 0 <= word < len(units)
            or clean(units[word][0]) != clean(edit["token"])
            or (i, word) in seen
        ):
            raise ValueError("This sung note no longer matches the original lead word.")
        seen.add((i, word))
        curve = []
        for u, shift in edit["steps"]:
            if (
                not isinstance(u, (int, float))
                or not 0 <= u < 1
                or type(shift) is not int
                or abs(shift) > 24
                or (curve and u <= curve[-1][0])
            ):
                raise ValueError(
                    "Choose ordered vocal notes within two octaves of their original pitch."
                )
            curve.append([float(u), shift])
        phrasing = rhythm(edit)
        if (not curve and not any(phrasing)) or (
            curve and (curve[0][0] != 0 or not any(delta for u, delta in curve))
        ):
            raise ValueError(
                "Choose a different pitch or timing on an existing sung note."
            )
        p = next(
            (x for x in patches if x["phrase"] == i and x["first"] <= word < x["last"]),
            None,
        )
        if p is None:
            token, length = units[word]
            start = q["start"] + sum(d for _, d in units[:word]) * 512 / 44100
            p = dict(
                phrase=i,
                first=word,
                last=word + 1,
                old=token,
                new=token,
                start=round(start, 6),
                end=round(start + length * 512 / 44100, 6),
                pitch_only=True,
            )
            patches.append(p)
        elif p["last"] - p["first"] != 1:
            raise ValueError(
                "A changed note shares this cut with other words. Use Only changed words or render the pitch separately."
            )
        if curve:
            p["pitch_steps"] = curve
        if any(phrasing):
            p["rhythm_ms"] = phrasing
            p["sheet_rhythm"] = True


def rhythm_label(values):
    shift, length = values
    return "   ·   ".join(
        text
        for text in (
            f"Start {shift:+d} ms" if shift else "",
            f"Length {length:+d} ms" if length else "",
        )
        if text
    )


def pitch_label(cut):
    parts = []
    steps = cut.get("pitch_steps", [])
    if steps:
        parts.append(" → ".join(f"{n:+d}" for _, n in steps) + " st")
    values = cut.get("applied_ms", rhythm(cut))
    if any(values):
        parts.append(rhythm_label(values))
    return "   ·   ".join(parts)


def by_name(root, name):
    """Resolve saved edit files. A metadata string can never select an outside path."""
    root = Path(root)
    if not EDIT.fullmatch(name):
        raise ValueError("Unknown lyric edit.")
    return root / (name + ".flac")


def all_edits(root):
    root = Path(root)
    names = [
        p.stem
        for p in root.glob("Lyric edit *.flac")
        if EDIT.fullmatch(p.stem) and p.is_file() and p.with_suffix(".json").is_file()
    ]
    return sorted(names, key=lambda p: int(EDIT.fullmatch(p)[1]), reverse=True)


def tracks(root, name):
    import stem_audio

    file = by_name(root, name)
    meta = json.loads(file.with_suffix(".json").read_text())
    folder = file.with_suffix("")
    # Legacy edits were stored only as a mix with the recorded band.
    if meta.get("original_recording", True):
        return [file]
    if not BASE.fullmatch(meta.get("base", "")):
        raise ValueError("Invalid base take for the lyric edit.")
    parts = stem_audio.generated_files(file.parent / meta["base"])
    return [folder / p.name if p.stem in ("Singing", "Backing") else p for p in parts]


def revisions(root, base):
    """Offer saved performances only on the timeline that produced them."""
    names = []
    for name in all_edits(root):
        try:
            meta = json.loads(by_name(root, name).with_suffix(".json").read_text())
            if meta.get("base") == base:
                names.append(name)
        except (ValueError, TypeError, AttributeError, OSError):
            continue
    return names


def previous(root, base, patches, selected=None, *, restore_phrasing=True):
    """Restore a chosen edit exactly, otherwise recall reviewed cut times."""
    saved = {}
    for name in [selected] if selected else all_edits(root):
        try:
            info = json.loads(by_name(root, name).with_suffix(".json").read_text())
            if info.get("base") != base:
                continue
            for cut in info.get("changes", []):
                if cut.get("reviewed") or (
                    selected and info.get("lead_mode") == "word_studio"
                ):
                    key = cut["phrase"], cut["first"], cut["last"], clean(cut["old"])
                    saved.setdefault(key, cut)
        except (ValueError, TypeError, KeyError, AttributeError, OSError):
            continue
    for p in patches:
        cut = saved.get((p["phrase"], p["first"], p["last"], clean(p["old"])))
        if p.get("timing") == "swap" and (
            not selected
            or not cut
            or (cut.get("sample") or {}).get("id") != p["sample"]["id"]
        ):
            continue
        if cut:
            p.update(
                start=cut["start"], end=cut["end"], timing="last review", reviewed=True
            )
            if cut.get("context"):
                p["context"] = cut["context"]
            if "reference" in cut:
                p["reference"] = cut["reference"]
            if clean(cut["new"]) == clean(p["new"]):
                if cut.get("pronounce") and not p.get("pronounce") and not p.get("sample"):
                    p["pronounce"] = cut["pronounce"]
                if "take" in cut:
                    p["take"] = take_number(cut)
                if "voicing" in cut:
                    p["voicing"] = voicing(cut)
                if "mix_balance" in cut:
                    p["mix_balance"] = balance(cut)
                if "vocal_controls" in cut:
                    p["vocal_controls"] = fine(cut)
                if "guide" in cut:
                    p["guide"] = guide(cut)
                if "diction" in cut and ("pronounce" not in p or p["pronounce"] == cut.get("pronounce")):
                    p["diction"] = diction(cut)
                # Rephrasing is a creative edit, not a cut correction.
                # Only recall it when a user explicitly loads that take.
                if (
                    selected
                    and restore_phrasing
                    and "rhythm_ms" in cut
                    and (p.get("sheet_rhythm") or not cut.get("sheet_rhythm"))
                ):
                    p["rhythm_ms"] = rhythm(cut)
    return patches


def captions(root, base, lyrics):
    """Keep reviewed display cues when editing the same underlying take.

    A caption can span different lines than the singer's melody. Project
    unambiguous single word changes onto those lines. For a structural edit
    or a conflict, keep the user's new lyrics verbatim.
    """
    for label in all_edits(root):
        try:
            path = by_name(root, label)
            info = json.loads(path.with_suffix(".json").read_text())
            if info.get("base") != base or not info.get("reviewed_captions"):
                continue
            prior = info["editor_text"]
            visible = path.with_suffix(".lrc").read_text(encoding="utf-8-sig")
            if not isinstance(prior, str) or not visible.strip():
                continue
            if lyrics.strip() == prior.strip():
                return visible
            old = comparison_tokens(prior)
            new = comparison_tokens(lyrics)
            if len(new) != len(old):
                break
            shown = comparison_tokens(visible)
            source = [clean(m[0]) for m in old]
            target = [clean(m[0]) for m in shown]
            mapping = {}
            for a, b, n in difflib.SequenceMatcher(
                None, source, target, autojunk=False
            ).get_matching_blocks():
                mapping.update((a + i, b + i) for i in range(n))
            edits = [i for i in range(len(old)) if old[i][0] != new[i][0]]
            if not edits or not all(i in mapping for i in edits):
                break
            for i in reversed(edits):
                position = shown[mapping[i]]
                visible = (
                    visible[: position.start()] + new[i][0] + visible[position.end() :]
                )
            return visible
        except (ValueError, TypeError, KeyError, AttributeError, OSError):
            continue
    return lyrics


def comparison_tokens(text):
    """Keep character offsets intact while ignoring headings and LRC tags."""
    masked = re.sub(r"\[[^\[\]\n]+\]", lambda m: " " * len(m[0]), text)
    return list(TOKEN.finditer(masked))


def audition_span(text, line, last=None):
    """Include the selected cues and a little context on both sides."""
    lines = text.splitlines()
    if last is None:
        last = line
    if type(line) is not int or type(last) is not int or not 0 <= line <= last < len(lines):
        return None

    def stamp(row):
        hit = TIMED.match(row)
        if not hit:
            return None
        m, s = hit[1].strip()[1:-1].split(":")
        return 60 * int(m) + float(s)

    start = stamp(lines[line])
    tail = stamp(lines[last])
    if start is None or tail is None or not 0 <= start <= tail <= 86400:
        return None
    end = next(
        (
            x
            for x in map(stamp, lines[last + 1 :])
            if x is not None and x > tail + 0.12
        ),
        tail + 5,
    )
    left = max(0.0, start - 0.34)
    return left, min(tail - start + 10.0, max(1.0, end + 0.29 - left))


def comparison(reference, text, *, boundaries=()):
    """Plain or timed English words. Minimum edit distance with a backtrace."""

    def tokens(s):
        return [
            clean(w).replace("'", "")
            for w in (match[0] for match in comparison_tokens(s))
        ]

    ref = tokens(reference)
    pred = tokens(text)
    if not ref:
        raise ValueError("Paste the lyrics or open a lyrics file first.")
    if max(len(ref), len(pred)) > 5000 or len(ref) * len(pred) > 4_000_000:
        raise ValueError("Compare shorter passages at a time.")
    result, positions, matches = [], [], []
    counts = [0, 0, 0]
    start = offset = 0
    for stop, end in (*boundaries, (len(ref), len(pred))):
        if not (start <= stop <= len(ref) and offset <= end <= len(pred)):
            raise ValueError("The matched lyric sections are out of order.")
        for i, j, op in reversed(_alignment(ref[start:stop], pred[offset:end])):
            i += start
            j += offset
            a = ref[i - 1] if op != 2 else ""
            b = pred[j - 1] if op != 1 else ""
            if a != b:
                result.append((i if a else None, j if b else None, a, b))
                positions.append(j)
                counts[op] += 1
            else:
                matches.append((i - 1, j - 1))
        start, offset = stop, end
    return dict(
        words=len(ref),
        substitutions=counts[0],
        deletions=counts[1],
        insertions=counts[2],
        wer=sum(counts) / len(ref),
        differences=result,
        positions=positions,
        matches=matches,
    )


def _alignment(ref, pred):
    """Backtrace one passage. A confirmed repeat boundary never shifts a verse."""
    prev = list(range(len(pred) + 1))
    steps = []
    for i, w in enumerate(ref, 1):
        trace = bytearray(len(pred) + 1)
        cost = [i]
        for j, y in enumerate(pred, 1):
            same = prev[j - 1] + (w != y)
            delete = prev[j] + 1
            insert = cost[-1] + 1
            best = min(same, delete, insert)
            cost.append(best)
            # With an unmatched word followed by an extra word, prefer the
            # aligned substitution. A stray ad-lib after the last line must
            # not displace a plausible correction on that line.
            if same == best and w == y:
                trace[j] = 0
            elif delete == best and i > j:
                trace[j] = 1
            elif insert == best and j > i:
                trace[j] = 2
            else:
                trace[j] = 0 if same == best else 1 if delete == best else 2
        steps.append(trace)
        prev = cost
    path = []
    i, j = len(ref), len(pred)
    while i or j:
        op = 2 if not i else 1 if not j else steps[i - 1][j]
        path.append((i, j, op))
        i -= op != 2
        j -= op != 1
    return path


def reference_rows(reference, text, stats):
    """Offer changes on timed lead lines with a clear destination.

    The sequence alignment can associate unrelated verses, so a caller
    must check confidence or ask for a selection. Keep the original spellings,
    including apostrophes, separate from the normalized scoring tokens.
    """
    ref = comparison_tokens(reference)
    words = comparison_tokens(text)
    rows = []
    gaps = stats.get("positions", [])
    for order, (a, b, _, _) in enumerate(stats["differences"]):
        old = words[b - 1] if b else None
        other = ref[a - 1] if a else None
        # A missing word is actionable only between two existing words
        # on one lead line. Avoid guessing the side of a cue boundary.
        between = gaps[order] if not b and order < len(gaps) else 0
        pos = old.start() if old else None
        if 0 < between < len(words):
            left, right = words[between - 1], words[between]
            gap = text[left.end() : right.start()]
            if gap and all(ch in " \t,." for ch in gap):
                pos = right.start()
        number = text.count("\n", 0, pos) if pos is not None else None
        line = None
        if pos is not None:
            end = text.find("\n", pos)
            line = TIMED.match(
                text[text.rfind("\n", 0, pos) + 1 : end if end >= 0 else None]
            )
        correction = manual = None
        cue = ""
        kind = "replace" if other and old else "add" if other else "remove"
        if line:
            cue = line[1].strip("[] \t\r")
            body = line[2].strip()
            if body and not (body.startswith("(") and body.endswith(")")):
                if kind == "replace":
                    token = other[0]
                    if old[0][0].isupper() and token[0].islower():
                        token = token[0].upper() + token[1:]
                    correction = (old.start(), old.end(), token)
                elif kind == "add":
                    correction = (pos, pos, other[0] + " ")
                elif len(comparison_tokens(body)) > 1:
                    correction = (old.start(), old.end(), "")
                elif not any(mark in body for mark in "()[]"):
                    # The last word in a cue needs an explicit decision.
                    # Never offer the automatic matcher a whole-cue removal.
                    manual = (old.start(), old.end(), "")
        rows.append(
            dict(
                order=order,
                kind=kind,
                cue=cue,
                line=number,
                reference=other[0] if other else "",
                current=old[0] if old else "",
                correction=correction,
                manual=manual,
                excerpt=line[2].strip() if line else "",
            )
        )
    return rows


def _erase_word(text, a, b):
    """Remove an adjacent separator without reformatting the rest of the line."""
    hyphens = "-‐‑"
    if b < len(text) and text[b] in hyphens and TOKEN.match(text, b + 1):
        b += 1
    elif a > 1 and text[a - 1] in hyphens and text[a - 2].isalnum():
        a -= 1
    else:
        sep = re.match(r"[,;:]?[ \t]+", text[b:])
        if sep and (TOKEN.match(text, b + sep.end()) or text.startswith("(", b + sep.end())):
            b += sep.end()
        elif b == len(text) or text[b] in "\r\n.,!?;:":
            while a and text[a - 1] in " \t":
                a -= 1
            if a and text[a - 1] in ",;:" and b < len(text) and text[b] in ".!?":
                a -= 1
    return text[:a] + text[b:]


def apply_reference(text, selected, *, allow_clear=False):
    """Change only the checked words, keeping timings, punctuation and replies."""
    changes = {
        (a, b, r.get("order", 0), value)
        for r in selected
        if r["correction"]
        for a, b, value in [r["correction"]]
    }
    tidy = {
        r["line"] for r in selected if r.get("kind") == "remove" and r["correction"]
    }
    # Apply right to left. At the same insertion point, keep the order in
    # the reference, even if the user selected rows in reverse order.
    for a, b, _, token in sorted(changes, reverse=True):
        text = text[:a] + token + text[b:] if token else _erase_word(text, a, b)
    if tidy:
        lines = text.splitlines(keepends=True)
        for i in tidy:
            body = lines[i].rstrip("\r\n")
            line = TIMED.match(body)
            if line is None or not comparison_tokens(line[2]):
                if allow_clear and line and not any(mark in line[2] for mark in "()[]"):
                    lines[i] = line[1].rstrip() + lines[i][len(body):]
                    continue
                raise ValueError(
                    f"Leave at least one word on line {i + 1}. Use Save lyrics to remove a whole line."
                )
        text = "".join(lines)
    return text, len(changes)
