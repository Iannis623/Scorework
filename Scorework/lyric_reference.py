"""Match supplied lyrics to the lead without replacing the song's timeline.

Shared by the desktop and transcription worker. No audio models or network.
"""

from bisect import bisect_left, bisect_right
from collections import Counter, deque
from dataclasses import dataclass, replace
from pathlib import Path
import re
import unicodedata

import word_edits as edits
import lyric_subtitles


MAX_BYTES = 256 * 1024
_STAMP = re.compile(r"\[(\d{1,4}):([0-5]?\d(?:[.,]\d+)?)\]")
_TAGS = re.compile(r"\[[^\[\]\n]*\]|<\d+:\d+(?:[.,]\d+)?>")
_REPLIES = re.compile(r"\([^()\n]*\)")
_LINK = re.compile(r"(?:https?://|www\.|genius\.com/)\S+", re.I)
_HEADER = re.compile(r"(?:\d+\s+contributors?|translations?|lyrics|embed)", re.I)
_GENIUS = re.compile(r"https://(?:www\.)?genius\.com/([\w%-]+-lyrics)/?(?:[?#]\S*)?", re.I)
_SECTION = re.compile(r"^\[(?!\d)[^\]\n]+\]$")


def genius_page(text):
    """Only offer to open a single, explicit song URL in the user's browser."""
    hit = _GENIUS.fullmatch(text.strip())
    return "https://genius.com/" + hit[1] if hit else ""


def page_lyrics(text):
    """Trim navigation, related tracks and credits from a copied Genius page."""
    if "lyrics" not in text.casefold() and "you might also like" not in text.casefold():
        return text
    rows = [s.strip() for s in text.splitlines() if s.strip()]
    start = next((i + 1 for i, row in enumerate(rows) if row.casefold().endswith(" lyrics")
                  and ((i > 0 and re.fullmatch(r"[\d,]+\s+contributors?", rows[i-1], re.I))
                       or (i + 1 < len(rows) and _SECTION.fullmatch(rows[i+1])))), 0)
    if not start and not any(_SECTION.fullmatch(row) for row in rows):
        return text
    kept = []
    i = start
    while i < len(rows):
        key = rows[i].casefold()
        if start and key in ("embed", "q&a", "credits", "about"):
            break
        if key == "you might also like":
            # Only skip a bounded list which leads back to a named section.
            following = next((j for j in range(i + 1, min(i + 25, len(rows)))
                              if _SECTION.fullmatch(rows[j])), None)
            if following is not None:
                i = following
                continue
        kept.append(rows[i])
        i += 1
    return "\n".join(kept)


def _read(path):
    """Read ordinary desktop text files, including those saved by Windows."""
    with Path(path).open("rb") as stream:
        raw = stream.read(MAX_BYTES + 1)
    if len(raw) > MAX_BYTES:
        raise ValueError("Choose a lyric file smaller than 256 KB.")
    try:
        encoding = "utf-16" if raw.startswith((b"\xff\xfe", b"\xfe\xff")) else "utf-8-sig"
        text = raw.decode(encoding)
    except UnicodeError:
        raise ValueError("Save the lyrics as UTF-8 or UTF-16 text, then try again.") from None
    if "\x00" in text:
        raise ValueError("Choose a text lyric file.")
    return text


def supplied(text, *, subtitles=False):
    if len(text) > MAX_BYTES:
        raise ValueError("Choose a lyric file smaller than 256 KB.")
    cues = lyric_subtitles.captions(text, required=subtitles)
    return lyric_subtitles.as_lyrics(cues, time_text) if cues else page_lyrics(text)


def load(path):
    text = supplied(_read(path), subtitles=Path(path).suffix.lower() in (".srt", ".vtt"))
    prepare(text)
    return text


def load_timed(path):
    """Read subtitle times or expand each timestamp on a repeated LRC line."""
    text = _read(path)
    cues = lyric_subtitles.captions(text, required=Path(path).suffix.lower() in (".srt", ".vtt"))
    if cues:
        return lyric_subtitles.as_lyrics(cues, time_text)
    rows, tags = [], []
    length = 0
    for i, raw in enumerate(text.splitlines(), 1):
        row = raw.strip()
        if not row:
            continue
        if re.match(r"^\[[a-z]+:", row, re.I):
            tags.append(row)
            continue
        stamps = []
        at = 0
        while stamp := _STAMP.match(row, at):
            stamps.append(time_ms(stamp[0][1:-1]))
            at = stamp.end()
        if not stamps:
            raise ValueError(f"Check the timestamp on lyric line {i}. Use Match lyrics for plain text.")
        body = re.sub(r"<\d+:\d+(?:[.,]\d+)?>", "", row[at:]).strip()
        length += len(stamps) * (len(body) + 15)
        if length > MAX_BYTES:
            raise ValueError("The expanded lyrics are too long. Use a shorter passage.")
        rows.extend((ms, body) for ms in stamps)
    if not any(edits.TOKEN.search(body) for _, body in rows):
        raise ValueError("Choose a timed file with at least one lyric.")
    return "\n".join(tags + [f"[{time_text(t)}]{s}" for t, s in sorted(rows, key=lambda x: x[0])])


def export_lyrics(text, suffix, duration=0):
    """Make a copy of the current draft. Project saves and audio stay separate."""
    suffix = suffix.lower()
    if suffix not in (".srt", ".vtt", ".txt", ".lrc"):
        raise ValueError("Choose an LRC, SRT, WebVTT or TXT filename.")
    rows = []
    for i, line in enumerate(text.splitlines(), 1):
        line = line.strip()
        if not line or re.match(r"^\[[a-z]+:", line, re.I):
            continue
        stamp = _STAMP.match(line)
        if not stamp:
            raise ValueError(f"Check the timestamp on lyric line {i}.")
        ms = time_ms(stamp[0][1:-1])
        body = line[stamp.end():].strip()
        if rows and ms < rows[-1][0]:
            raise ValueError(f"Check the order of the times on lyric line {i}.")
        rows.append((ms, body))
    if not any(words for _, words in rows):
        raise ValueError("Add at least one timed lyric before exporting.")
    if suffix == ".lrc":
        return text.rstrip("\r\n") + "\n"
    if suffix == ".txt":
        return "\n".join(words for _, words in rows if words) + "\n"
    return lyric_subtitles.render(rows, webvtt=suffix == ".vtt", duration=duration)


def _keys(text):
    return tuple(edits.clean(m[0]).replace("'", "") for m in edits.comparison_tokens(text))


def without_replies(row, *, keep_delimiters=False):
    """Mask even nested responses, leaving all character positions intact."""
    if "(" not in row:
        return row
    depth = 0
    visible = []
    for char in row:
        if char == "(":
            depth += 1
        if not depth or char in "\r\n" or (keep_delimiters and char in "()"):
            visible.append(char)
        else:
            visible.append(" ")
        if char == ")" and depth:
            depth -= 1
    return "".join(visible)


def prepare(text, *, repeats=None, sources=None):
    """Extract lead words in singing order, including multi-stamp LRC repeats."""
    if "\x00" in text or len(text) > MAX_BYTES:
        raise ValueError("Choose a plain lyric file smaller than 256 KB.")
    originals = enumerate(text.splitlines()) if sources is not None else None
    text = unicodedata.normalize("NFC", text.strip("\ufeff \t\r\n"))
    if _LINK.fullmatch(text):
        raise ValueError("Open the page in your browser, copy the lyrics and paste them over this link.")
    lines = []
    echoes = {}
    multiple = False
    length = 0
    for row in supplied(text).splitlines():
        row = row.strip()
        if not row or _LINK.fullmatch(row) or (not lines and _HEADER.fullmatch(row)):
            continue
        # Retain physical line numbers for the desktop even when the pasted
        # page has headings or LRC lines expand into several performances.
        origin = None
        if originals is not None:
            origin = next((i for i, raw in originals
                           if unicodedata.normalize("NFC", raw.strip().strip("\ufeff").strip()) == row), None)
        stamps = _STAMP.findall(row)
        visible = _TAGS.sub(" ", row).strip()
        if repeats is not None and not stamps and lines and _REPLIES.fullmatch(visible):
            candidate = _keys(visible)
            if 3 <= len(candidate) <= 16 and candidate == _keys(lines[-1][1]):
                echoes[len(lines) - 1] = origin
        body = " ".join(without_replies(visible).split())
        if not edits.TOKEN.search(body) or body.casefold() == "embed":
            continue
        # LRC often stores each chorus once with several playback times.
        multiple |= len(stamps) > 1
        length += max(1, len(stamps)) * (len(body) + 1)
        if length > MAX_BYTES:
            raise ValueError("The expanded lyrics are too long. Use a shorter passage.")
        if stamps:
            lines.extend((int(m) * 60 + float(s.replace(",", ".")), body, origin) for m, s in stamps)
        else:
            lines.append((None, body, origin))
    if multiple and all(t is not None for t, _, _ in lines):
        lines.sort(key=lambda pair: pair[0])
    elif repeats is not None:
        repeats.extend(sorted(echoes))
    if sources is not None:
        sources.extend((origin, echoes.get(i)) for i, (_, _, origin) in enumerate(lines))
    lead = "\n".join(line for _, line, _ in lines)
    if not lead:
        raise ValueError("Paste the lead lyrics or open a text or LRC file.")
    if len(edits.comparison_tokens(lead)) > 5000:
        raise ValueError("Compare shorter passages at a time.")
    return lead


def _mask(text):
    """Hide backing vocals and metadata without moving any editor offsets."""
    return "".join(
        without_replies(row, keep_delimiters=True) if edits.TIMED.match(row) else re.sub(r"[^\r\n]", " ", row)
        for row in text.splitlines(keepends=True)
    )


def _line_numbers(text, tokens):
    breaks = [m.start() for m in re.finditer("\n", text)]
    return [bisect_right(breaks, token.start()) for token in tokens]


def _paired_repeats(reference, repeats, masked, stats):
    """Include a parenthesized echo only if both performances already exist.

    A printed chorus may end in a repeated line in parentheses. A recognizer
    can put both copies on the lead track, with the same error in each one.
    Require two identical runs in the recording between matching context.
    If the words disagree, also require a clean occurrence elsewhere.
    """
    rows = reference.splitlines()
    keys = [_keys(row) for row in rows]
    occurrences = Counter(keys)
    heard = _keys(masked)
    lines = _line_numbers(masked, edits.comparison_tokens(masked))
    positions = dict(stats["matches"])
    starts = [0]
    for row in keys:
        starts.append(starts[-1] + len(row))
    confirmed = []
    boundaries = []
    extra = 0
    for index in repeats:
        phrase = keys[index]
        a, b = starts[index:index+2]
        if not 3 <= len(phrase) <= 16 or len(set(phrase)) < 3:
            continue
        # Pin the start to the preceding words, and allow up to two
        # misheard opening words in the following line.
        left = positions.get(a - 1, -2) + 1 if a else 0
        if left < 0 or (a >= 2 and positions.get(a - 2) != left - 2):
            continue
        right = len(heard) if b == starts[-1] else next(
            (positions[i] - (i - b) for i in range(b, b + 3)
             if i in positions and positions.get(i+1) == positions[i] + 1), -1)
        middle = (left + right) // 2
        first = heard[left:middle]
        if right <= left or abs(len(first) - len(phrase)) > 1 or first != heard[middle:right]:
            continue
        if (lines[middle - 1] - lines[left] > 1 or lines[right - 1] - lines[middle] > 1
                or lines[middle] - lines[middle - 1] > 1):
            continue
        if first != phrase:
            if occurrences[phrase] < 2 or len(set(first)) < 3 or first[0] != phrase[0]:
                continue
            if not any(heard[i:i+len(phrase)] == phrase for i in range(len(heard))
                       if i + len(phrase) <= left or i >= right):
                continue
        if boundaries and left < boundaries[-1][1]:
            continue
        rows[index] += "\n" + rows[index]
        boundaries.extend([(a + extra, left), (b + extra, middle)])
        extra += len(phrase)
        boundaries.append((b + extra, right))
        confirmed.append((b + extra - 2 * len(phrase), b + extra, left, right))
    return "\n".join(rows), boundaries, confirmed


def _edge_add(rows, a, b, source, ref_lines, words, lines, adjacent):
    """Additions at a cue break must share a reference line with just one side."""
    if 0 < b < len(words) and lines[b] != lines[b - 1] + 1:
        return
    last = a + len(rows) - 1
    if ref_lines[a] != ref_lines[last]:
        return
    left = a > 0 and ref_lines[a] == ref_lines[a - 1]
    right = last + 1 < len(ref_lines) and ref_lines[last] == ref_lines[last + 1]
    # When one cue ends in a replacement which also resolves a split word,
    # keep the extra token with that substitution instead of moving the next cue.
    if left and right and 0 < b < len(words) and len(rows) == 1 and len(adjacent) == 1:
        left, right = lines[b - 1] in adjacent, lines[b] in adjacent
    if left == right or (left and not b) or (right and b == len(words)):
        return
    index = b - 1 if left else b
    pos = words[index].end() if left else words[index].start()
    line = edits.TIMED.match(source[lines[index]])
    if line and "(" not in line[2]:
        for row in rows:
            token = row["reference"]
            row.update(cue=line[1].strip("[] \t\r"), line=lines[index], excerpt=line[2].strip(),
                       correction=(pos, pos, " " + token if left else token + " "))


def _reason(block, count, size, before, after, local, aligned, same_phrase, supported):
    """One decision per run between exact anchors. Never apply half a phrase."""
    if not aligned:
        return "Too few matching words. Check the song, version and repeats."
    if any(not row["correction"] for row in block):
        return "No clear place in a timed lead line."
    if not local and (count != size or min(before, after) < 2):
        return "No matching words in the surrounding cues."
    if not before or not after:
        if count == size == 1 and max(before, after) >= 2 and local:
            return ""
        if same_phrase and count and max(before, after) >= 2:
            if max(count, size) <= 5 and abs(count - size) <= 1:
                return ""
        return "The start or end of the supplied lyrics may be incomplete."
    if not count or not size:
        if max(count, size) > 2 or (max(count, size) > 1 and before + after < 4):
            return "Check the number of words in this phrase."
    elif count == size:
        if count > 6 or (count > 2 and max(before, after) < count):
            return "Too many consecutive words differ."
    elif max(count, size) > 5 or abs(count - size) > 2 or (not supported and max(count, size) > 2):
        return "Check the wording and timing of this phrase."
    return ""


def _same_break(block, stats, ref_lines):
    """A written phrase break can disambiguate a split across two cues."""
    pairs = set()
    for row in block:
        i = stats["differences"][row["order"]][0]
        if i is None or row["line"] is None:
            return False
        pairs.add((ref_lines[i-1], row["line"]))
    if len(pairs) != 2:
        return False
    (a, b), (c, d) = sorted(pairs)
    return c == a + 1 and d == b + 1


def _gaps(matches, boundaries, n, m):
    """Unmatched runs and their original context, within one performance."""
    lo = offset = first = 0
    for hi, limit in (*boundaries, (n, m)):
        last = bisect_left(matches, (hi, -1), first)
        anchors = [(lo - 1, offset - 1), *matches[first:last], (hi, limit)]
        for index, ((pr, pw), (end, stop)) in enumerate(zip(anchors, anchors[1:])):
            a, b = pr + 1, pw + 1
            if a == end and b == stop:
                continue
            before = after = 0
            while index > before and anchors[index - before] == (pr - before, pw - before):
                before += 1
            while index + after < last - first and anchors[index + 1 + after] == (end + after, stop + after):
                after += 1
            # A second anchor can still support a phrase when the reader
            # missed an intervening word. Never count newly corrected words.
            nearby = (
                index >= 2 and index + 2 <= last - first
                and max(a - anchors[index-1][0], b - anchors[index-1][1]) <= 6
                and max(anchors[index+2][0] - end, anchors[index+2][1] - stop) < 6
            )
            yield a, b, end, stop, before, after, nearby
        lo, offset, first = hi, limit, last


def _locate_words(raw, sources, confirmed, ref_lines, rows, stats):
    """Associate each possible change with its exact word in the pasted text."""
    for start, _, _, _ in confirmed:
        line = ref_lines[start]
        sources.insert(line + 1, (sources[line][1], None))
    originals = raw.splitlines()
    positions = {}
    for row, (position, _, _, _) in zip(rows, stats["differences"]):
        if position is None:
            continue
        line = ref_lines[position - 1]
        number = sources[line][0]
        if number is None:
            continue
        if number not in positions:
            visible = _TAGS.sub(lambda hit: " " * len(hit[0]), originals[number])
            if not _REPLIES.fullmatch(visible.strip()):
                visible = without_replies(visible)
            positions[number] = list(edits.TOKEN.finditer(visible))
        idx = position - 1 - bisect_left(ref_lines, line)
        if idx < len(positions[number]):
            word = positions[number][idx]
            if edits.clean(word[0]) == edits.clean(row["reference"]):
                row["location"] = (number, word.start(), word.end())


def _placement_options(position, token, source, words, lines):
    """Offer explicit destinations for a missing word between timed lines."""
    options = {}
    if 0 < position < len(words) and lines[position - 1] == lines[position]:
        return options
    for side, index in (("previous", position - 1), ("next", position)):
        if not 0 <= index < len(words):
            continue
        line = edits.TIMED.match(source[lines[index]])
        if not line or any(c in line[2] for c in "()[]"):
            continue
        at_end = side == "previous"
        pos = words[index].end() if at_end else words[index].start()
        options[side] = dict(cue=line[1].strip("[] \t\r"), line=lines[index],
                             excerpt=line[2].strip(), correction=(pos, pos, " " + token if at_end else token + " "))
    return options


def compare(reference, text, *, locate=False):
    """Return all differences, plus a conservative batch of reversible edits."""
    repeats = []
    raw = reference
    sources = [] if locate else None
    reference = prepare(reference, repeats=repeats, sources=sources)
    masked = _mask(text)
    ref = edits.comparison_tokens(reference)
    words = edits.comparison_tokens(masked)
    if not words:
        raise ValueError("Transcribe the song or import timed lead lyrics first.")
    stats = edits.comparison(reference, masked)
    confirmed = []
    boundaries = []
    if repeats and 2 * len(stats["matches"]) >= max(len(words), len(ref)):
        reference, boundaries, confirmed = _paired_repeats(reference, repeats, masked, stats)
        if boundaries:
            ref = edits.comparison_tokens(reference)
            stats = edits.comparison(reference, masked, boundaries=boundaries)
    rows = edits.reference_rows(reference, masked, stats)
    matches = stats["matches"]
    # Neither a short excerpt nor a handful of common words can stand in for
    # the whole recording. Require at least half the words on both sides.
    aligned = len(matches) >= 2 and 2 * len(matches) >= max(len(words), len(ref))
    ref_lines = _line_numbers(reference, ref)
    if locate:
        _locate_words(raw, sources, confirmed, ref_lines, rows, stats)
    lines = _line_numbers(masked, words)
    source = text.splitlines()
    start = 0
    for a, b, end, stop, before, after, nearby in _gaps(matches, boundaries, len(ref), len(words)):
        count, size = end - a, stop - b
        # With no exact matches inside the gap, the shortest edit script
        # uses a substitution for each pair plus any extra or missing words.
        block = rows[start:start + max(count, size)]
        start += len(block)
        missing = [row for row in block if row["kind"] == "add" and not row["correction"]]
        if missing and len(missing) <= 2:
            i = missing[0]["order"]
            if all(stats["positions"][row["order"]] == stats["positions"][i] for row in missing):
                adjacent = {r["line"] for r in block if r["kind"] == "replace"}
                _edge_add(missing, stats["differences"][i][0] - 1, stats["positions"][i],
                          source, ref_lines, words, lines, adjacent)
        local = (before and b < len(words) and lines[b - 1] == lines[b]) or (
            after and stop > 0 and lines[stop - 1] == lines[stop])
        if not size and missing and all(r["correction"] for r in missing):
            local = True
        # At either end, trust a short phrase only when two existing words
        # continue the *same* line in both versions. A missing outro is not a
        # request to delete the last few sung words.
        same_phrase = (
            (not after and before >= 2 and ref_lines[a-2] == ref_lines[end-1]
             and lines[b-2] == lines[stop-1])
            or (not before and after >= 2 and ref_lines[end+1] == ref_lines[a]
                and lines[stop+1] == lines[b])
        )
        same_break = _same_break(block, stats, ref_lines)
        supported = min(before, after) >= 2 or (nearby and (max(before, after) >= 4 or same_break))
        reason = _reason(block, count, size, before, after, local, aligned, same_phrase, supported)
        if not reason and size and lines[b] != lines[stop - 1]:
            if lines[stop - 1] - lines[b] > 1:
                reason = "Several lines differ. Listen for a break or a repeated line."
            elif size != count and (not supported or (abs(count - size) > 1 and not same_break)):
                reason = "The phrase spans cues with different word counts."
        for row in block:
            row.update(auto=not reason, reason=reason)
            if row["line"] is not None:
                row["excerpt"] = edits.TIMED.match(source[row["line"]])[2].strip()
            elif locate and row["kind"] == "add":
                row["places"] = _placement_options(
                    stats["positions"][row["order"]], row["reference"], source, words, lines
                )
    for a, end, b, stop in confirmed:
        repeated = [row for row, (i, j, _, _) in zip(rows, stats["differences"])
                    if (i is None or a < i <= end) and (j is None or b < j <= stop)]
        if aligned and all(row["correction"] for row in repeated):
            for row in repeated:
                row.update(auto=True, reason="", repeated=True)
    automatic = [r for r in rows if r["auto"]]
    after, fixed = edits.apply_reference(text, automatic)
    summary = dict(words=len(ref), differences=len(rows), applied=fixed, review=len(rows) - fixed,
                   before=round(max(0, 1 - stats["wer"]), 6),
                   after=round(max(0, 1 - (len(rows) - fixed) / len(ref)), 6))
    if confirmed:
        summary["repeats"] = len(confirmed)
    return dict(rows=rows, text=after, summary=summary, aligned=aligned)


def time_ms(value):
    """Accept an LRC time or total seconds, with a decimal point or comma."""
    hit = re.fullmatch(r"(?:(\d{1,4}):)?(\d{1,6})(?:[.,](\d{1,3}))?", value.strip())
    if not hit or (hit[1] and (len(hit[2]) > 2 or int(hit[2]) >= 60)):
        raise ValueError("Enter a time like 01:23.45 or 83.45 seconds.")
    total = int(hit[1] or 0) * 60 + int(hit[2])
    if total >= 600000:
        raise ValueError("Enter a time below 10000 minutes.")
    return total * 1000 + int((hit[3] or "").ljust(3, "0"))


def time_text(ms):
    minutes, rest = divmod(ms, 60000)
    seconds, fraction = divmod(rest, 1000)
    suffix = f"{fraction:03d}" if fraction % 10 else f"{fraction // 10:02d}"
    return f"{minutes:02d}:{seconds:02d}.{suffix}"


@dataclass
class _Merge:
    """Enough information to split just this phrase without losing unrelated edits."""
    last: int
    old_start: str
    old_last: str
    old_words: dict
    old_groups: dict

    def shifted(self, delta):
        """A later Split should restore the lines on the newly aligned clock."""
        return replace(
            self, old_start=time_text(time_ms(self.old_start) + delta),
            old_last=time_text(time_ms(self.old_last) + delta),
            old_groups={i: group.shifted(delta) for i, group in self.old_groups.items()},
        )


class TimedDraft:
    """Keep typed words separate from match suggestions and the recording's timeline."""

    def __init__(self, text):
        self.source = text
        self.original = text.splitlines(keepends=True)
        self.times = []
        self.prefixes = []
        self.current = []
        self.starts = []
        start = 0
        for line in self.original:
            raw = line.rstrip("\r\n")
            hit = edits.TIMED.match(raw)
            self.times.append(hit[1].strip("[] \t") if hit else "")
            self.prefixes.append(hit[1] if hit else "")
            self.current.append(hit[2] if hit else raw)
            self.starts.append(start + len(self.prefixes[-1]))
            start += len(line)
        self.manual = {}
        self.owners = list(range(len(self.original)))
        self.merges = {}
        self.retimed = {}
        self.suggest(text)

    @property
    def changed(self):
        return bool(self.manual or self.merges or self.retimed)

    def cues(self):
        return [i for i, t in enumerate(self.times) if t and self.owners[i] == i]

    def stamp(self, index):
        first = self.owners[index]
        return self.retimed.get(first, self.times[first])

    def last(self, index):
        first = self.owners[index]
        return self.merges[first].last if first in self.merges else first

    def output_index(self, index):
        """Translate an original row to its line in the shorter, saved document."""
        first = self.owners[index]
        return first - sum(group.last - start for start, group in self.merges.items() if start < first)

    @staticmethod
    def _join(words):
        parts = [s.strip() for s in words if s.strip()]
        if parts and all(s.startswith("(") and s.endswith(")") for s in parts):
            return "(" + " ".join(s[1:-1].strip() for s in parts) + ")"
        return " ".join(parts)

    def phrase(self, first, last):
        first, last = self.owners[first], self.last(last)
        if first > last:
            raise ValueError("The last line must come after the first line.")
        if not all(self.times[first:last + 1]):
            raise ValueError("Choose consecutive timed lines without headings between them.")
        words = self.words()[first:last + 1]
        if len({s.strip().startswith("(") and s.strip().endswith(")") for s in words if s.strip()}) > 1:
            raise ValueError("Keep lead and backing vocals in separate phrases.")
        return words[0] if self.last(first) == last else self._join(words)

    def neighboring_pair(self, index):
        """Prefer the following line, then a preceding line with the same vocal part."""
        cues = self.cues()
        pos = cues.index(self.owners[index])
        choices = [(cues[i], cues[i + 1]) for i in (pos, pos - 1) if 0 <= i < len(cues) - 1]
        for first, last in choices:
            try:
                self.phrase(first, last)
            except ValueError:
                continue
            return first, last
        return choices[0] if choices else (index, index)

    def bounds(self, first, last, duration=0):
        """Bounds apply to the emitted cues, excluding lines about to be joined."""
        first, last = self.owners[first], self.last(last)
        before = next((i for i in range(first - 1, -1, -1) if self.times[i]), None)
        after = next((i for i in range(last + 1, len(self.times)) if self.times[i]), None)
        low = time_ms(self.stamp(before)) if before is not None else 0
        high = time_ms(self.stamp(after)) if after is not None else None
        if duration and duration > 0:
            end = round(duration * 1000)
            high = min(high, end) if high is not None else end
        return low, high

    def check_time(self, first, last, value, duration=0):
        ms = time_ms(value)
        low, high = self.bounds(first, last, duration)
        if ms < low:
            raise ValueError(f"Start at or after the previous line at {time_text(low)}.")
        if high is not None and ms > high:
            if duration and high == round(duration * 1000):
                raise ValueError(f"The song ends at {time_text(high)}. Choose an earlier start.")
            raise ValueError(f"The next line starts at {time_text(high)}. Start this line at or before that time.")
        return ms

    def shift_bounds(self, anchor, indices, duration=0):
        """Legal anchor times if just these cues move by the same number of ms."""
        chosen = set(indices)
        cues = self.cues()
        if anchor not in chosen or not chosen.issubset(cues):
            raise ValueError("Select timed lyrics to move together.")
        times = {i: time_ms(self.stamp(i)) for i in cues}
        low = 0
        high = end = min(round(duration * 1000), 599999999) if duration > 0 else 599999999
        # A disjoint selection can have a stationary neighbor on either side
        # of every line. Keep ties and backing responses at the same offset.
        earliest = latest = times[anchor]
        for pos, i in enumerate(cues):
            if i not in chosen:
                continue
            at = times[i]
            earliest, latest = min(earliest, at), max(latest, at)
            if pos and cues[pos - 1] not in chosen:
                low = max(low, times[anchor] + times[cues[pos - 1]] - at)
            if pos + 1 < len(cues):
                after = cues[pos + 1]
                if after not in chosen:
                    high = min(high, times[anchor] + times[after] - at)
                elif times[after] < at:
                    raise ValueError("Put the selected timestamps in order before moving them together.")
            if i in self.merges:
                # Keep the hidden clock valid too, in case the user splits
                # this phrase after moving the section.
                hidden = [time_ms(self.retimed.get(k, self.times[k])) for k in range(i + 1, self.last(i) + 1)]
                groups = [self.merges[i]]
                while groups:
                    group = groups.pop()
                    hidden.extend((time_ms(group.old_start), time_ms(group.old_last)))
                    groups.extend(group.old_groups.values())
                earliest = min(earliest, min(hidden))
                latest = max(latest, max(hidden))
        low = max(low, times[anchor] - earliest)
        high = min(high, end + times[anchor] - latest)
        if low > high:
            raise ValueError("These lines cannot fit here. Select fewer lines or adjust the neighboring times.")
        return low, high

    def check_shift(self, anchor, indices, value, duration=0):
        target = time_ms(value)
        low, high = self.shift_bounds(anchor, indices, duration)
        if target < low:
            raise ValueError(f"That would move a line too early. Set this time to {time_text(low)} or later.")
        if target > high:
            raise ValueError(f"That would move a line too late. Set this time to {time_text(high)} or earlier.")
        return target

    def shift(self, anchor, indices, value, duration=0):
        """Move timed lines as one edit. Never clip a subset to make it fit."""
        indices = set(indices)
        delta = self.check_shift(anchor, indices, value, duration) - time_ms(self.stamp(anchor))
        if not delta:
            return
        groups = {i: self.merges[i].shifted(delta) for i in indices if i in self.merges}
        for i in indices:
            for k in range(i, self.last(i) + 1):
                at = time_ms(self.retimed.get(k, self.times[k])) + delta
                if at == time_ms(self.times[k]):
                    self.retimed.pop(k, None)
                else:
                    self.retimed[k] = time_text(at)
        self.merges.update(groups)

    def set_phrase(self, first, last, value, words, duration=0):
        """Stage a timing, wording or grouping change. Reject invalid input before mutating."""
        first, last = self.owners[first], self.last(last)
        self.phrase(first, last)
        ms = self.check_time(first, last, value, duration)
        self.validate_words(words)
        if self.last(first) != last and not words.strip():
            raise ValueError("Enter the words for the combined phrase.")
        original_time = time_ms(self.times[first])
        if self.last(first) != last:
            old_groups = {i: group for i, group in self.merges.items() if first <= i <= last}
            old_words = {i: s for i, s in self.manual.items() if first <= i <= last}
            group = _Merge(last, self.stamp(first), self.stamp(last), old_words, old_groups)
            for i in old_groups:
                del self.merges[i]
            self.merges[first] = group
            self.owners[first:last + 1] = [first] * (last - first + 1)
        if ms == original_time:
            self.retimed.pop(first, None)
        else:
            self.retimed[first] = time_text(ms)
        self.reset_words(first)
        if words != self.suggestion(first):
            self.manual[first] = words
            for i in range(first + 1, last + 1):
                self.manual[i] = ""

    def split(self, index):
        """Restore the times, wording and earlier joins present before this merge."""
        first = self.owners[index]
        group = self.merges[first]
        low, high = self.bounds(first, group.last)
        if time_ms(group.old_start) < low or (high is not None and time_ms(group.old_last) > high):
            raise ValueError("Adjust the neighboring times before restoring these lines.")
        self.reset_words(first)
        del self.merges[first]
        self.owners[first:group.last + 1] = range(first, group.last + 1)
        self.merges.update(group.old_groups)
        for i, earlier in group.old_groups.items():
            self.owners[i:earlier.last + 1] = [i] * (earlier.last - i + 1)
        self.manual.update(group.old_words)
        if group.old_start == self.times[first]:
            self.retimed.pop(first, None)
        else:
            self.retimed[first] = group.old_start

    def reset_words(self, index):
        for i in range(self.owners[index], self.last(index) + 1):
            self.manual.pop(i, None)

    def suggestion(self, index):
        if self.owners[index] != index:
            return ""
        if index in self.merges:
            return self._join(self.suggested[index:self.last(index) + 1])
        return self.suggested[index]

    def span(self, row):
        """Locate the original word within the untimed display of a cue."""
        change = row["correction"] or row["manual"]
        if change is not None and row["line"] is not None:
            start = self.starts[row["line"]]
            return max(0, change[0] - start), max(0, change[1] - start)

    def suggest(self, text):
        """A new word choice must never overwrite an unrelated hand edit."""
        self.proposed = text.splitlines(keepends=True)
        if len(self.proposed) != len(self.original):
            raise ValueError("The number of timed lines changed. Check your lyrics.")
        self.suggested = []
        for line in self.proposed:
            raw = line.rstrip("\r\n")
            hit = edits.TIMED.match(raw)
            self.suggested.append(hit[2] if hit else raw)

    def words(self):
        return [self.manual.get(i, self.suggestion(i)) for i in range(len(self.suggested))]

    @staticmethod
    def validate_words(words):
        if _STAMP.search(words) or any(c in words for c in "\x00\r\n\u2028\u2029"):
            raise ValueError("Enter just the words of one phrase. Set its time separately.")

    def edit(self, lines):
        if len(lines) != len(self.original):
            raise ValueError("Keep one line per timestamp. Use Edit vocals to add or remove lines.")
        manual = {}
        for i, words in enumerate(lines):
            if words == self.suggestion(i):
                continue
            if self.owners[i] != i:
                raise ValueError("This line is part of the phrase above. Edit that phrase or split it first.")
            if not self.times[i]:
                raise ValueError("Only timed lyrics can be edited here.")
            self.validate_words(words)
            manual[i] = words
            for j in range(i + 1, self.last(i) + 1):
                manual[j] = ""
        self.manual = manual

    def result(self):
        """Return the same text that will be applied, including untouched LRC metadata."""
        lines = self.proposed.copy()
        words = self.words()
        for index in set(self.manual) | set(self.merges) | set(self.retimed):
            if self.owners[index] != index:
                continue
            end = self.last(index)
            raw = self.original[end]
            ending = raw[len(raw.rstrip("\r\n")):]
            prefix = self.prefixes[index]
            if index in self.retimed:
                prefix = prefix.replace(self.times[index], self.stamp(index), 1)
            lines[index] = (prefix + words[index] if words[index].strip() else prefix.rstrip()) + ending
            for j in range(index + 1, end + 1):
                lines[j] = ""
        changed = [i for i, pair in enumerate(zip(self.original, lines)) if pair[0] != pair[1]]
        affected = {self.output_index(i) for i in changed}
        return "".join(lines), len(affected), min(affected, default=None)

    def valid(self):
        return bool(edits.comparison_tokens(_mask(self.result()[0])))


@dataclass
class _ReviewStep:
    label: str
    state: tuple
    line: int | None
    row: int | None
    before: int | None
    after: int | None


class ReviewHistory:
    """Keep only the editable parts of one comparison, never copies of the song."""

    def __init__(self, review, draft):
        self.past = deque(maxlen=80)
        self.future = deque(maxlen=80)
        self.current = self._state(review, draft)
        self.typing = None

    @staticmethod
    def _state(review, draft):
        # Merge records are immutable once inserted, including nested groups.
        return review.decisions(), draft.manual.copy(), draft.merges.copy(), draft.retimed.copy()

    def record(self, review, draft, label, *, line=None, row=None, typing=None, before=None, after=None):
        updated = self._state(review, draft)
        if updated == self.current:
            return
        # Follow the editor's undo boundaries instead of recording every key.
        if typing is not None and typing == self.typing:
            self.past[-1].after = after
        else:
            self.past.append(_ReviewStep(label, self.current, line, row, before, after))
        self.current = updated
        self.typing = typing
        self.future.clear()

    def move(self, review, draft, *, redo=False):
        source, target = (self.future, self.past) if redo else (self.past, self.future)
        step = source.pop()
        self.current, step.state = step.state, self.current
        target.append(step)
        self.typing = None
        choices, manual, merges, times = self.current
        for item in review.rows:
            review.set_choice(item, choices.get(item["key"], item["default"]))
        draft.manual = manual.copy()
        draft.merges = merges.copy()
        draft.retimed = times.copy()
        draft.owners = list(range(len(draft.original)))
        for first, group in merges.items():
            draft.owners[first:group.last + 1] = [first] * (group.last - first + 1)
        preview = review.preview()
        draft.suggest(preview[0])
        return preview, step.line, step.row, step.after if redo else step.before


class Review:
    """Stage per-occurrence choices against one immutable timed transcript."""

    def __init__(self, text, plan, *, second_reading=False, previous=None):
        self.text = text
        self.stats = plan["summary"]
        self.aligned = plan["aligned"]
        self.second_reading = second_reading
        self.rows = []
        seen = Counter()
        for diff in plan["rows"]:
            # Never transfer a choice to another occurrence of a repeated word.
            # Insertions at the same offset can themselves contain repetitions.
            # A supplied word stays in place even when an earlier fix changes
            # the length of the timed text. Include the cue for multi-time LRC.
            key = (diff["line"], diff.get("location"), diff["current"], diff["reference"])
            seen[key] += 1
            key = (key, seen[key])
            default = "auto" if diff["auto"] and not second_reading else "review"
            pick = (previous or {}).get(key, default)
            row = dict(diff, key=key, default=default)
            self.set_choice(row, pick)
            self.rows.append(row)

    def decisions(self):
        return {r["key"]: r["choice"] for r in self.rows if r["choice"] != r["default"]}

    @staticmethod
    def can_use(row):
        return bool(row["correction"] or row["manual"] or row.get("places"))

    @staticmethod
    def destinations(selection):
        """None for ordinary edits, otherwise only placements shared by all selected words."""
        if not any(row.get("places") for row in selection):
            return None
        return {
            side: place for side, place in selection[0].get("places", {}).items()
            if all(row.get("places", {}).get(side, {}).get("line") == place["line"] for row in selection)
        }

    @staticmethod
    def set_choice(row, choice):
        if row.get("places"):
            if choice in row["places"]:
                row.update(row["places"][choice])
            else:
                row.update(cue="", line=None, excerpt="", correction=None)
                if choice != "current":
                    choice = "review"
        row["choice"] = choice

    def choose(self, selection, choice):
        if choice == "provided" and not all(map(self.can_use, selection)):
            raise ValueError("A word has no clear time. Choose a line manually.")
        if choice == "provided" and self.destinations(selection) is not None:
            raise ValueError("Choose where to place the missing words.")
        if choice in ("previous", "next") and choice not in (self.destinations(selection) or {}):
            raise ValueError("Select missing words for one cue at a time.")
        changed = [(r, r["choice"]) for r in selection]
        for row in selection:
            self.set_choice(row, choice or row["default"])
        try:
            return self.preview()
        except ValueError:
            for row, prior in changed:
                self.set_choice(row, prior)
            raise

    def preview(self):
        selected = [
            dict(r, correction=r["correction"] or r["manual"])
            for r in self.rows if r["choice"] in ("auto", "provided", "previous", "next")
        ]
        if not selected:
            return self.text, 0, None
        after, count = edits.apply_reference(self.text, selected, allow_clear=True)
        if not edits.comparison_tokens(_mask(after)):
            raise ValueError("Keep at least one lead word in the song.")
        return after, count, min(r["line"] for r in selected)
