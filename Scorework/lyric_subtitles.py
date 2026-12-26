"""Convert local subtitle cues into timed lyric lines without a media player."""

import html
from itertools import groupby
import re


_TIME = r"(?:(?:\d{1,3}):)?[0-5]?\d:[0-5]\d[.,]\d{1,3}"
_CLOCK = re.compile(rf"^({_TIME})[ \t]*-->[ \t]*({_TIME})(?:[ \t].*)?$")
_TAG = re.compile(
    rf"<(?:/?(?:b|i|u|s|font|c|v|ruby|rt|lang)(?:[.\s][^<>]*)?|{_TIME})>", re.I
)
_HEADER = re.compile(r"^WEBVTT(?:[ \t].*)?$")
_META = re.compile(r"^(?:NOTE|REGION|STYLE)(?:[ \t].*)?$")
_CUE = re.compile(r"(?m)^[ \t]*\d{1,3}:\d\d(?::\d\d)?[.,]\d+[ \t]*-->")


def millis(stamp):
    clock, fraction = stamp.replace(",", ".").split(".")
    total = 0
    for unit in clock.split(":"):
        total = 60 * total + int(unit)
    if total >= 600000:
        raise ValueError("Choose subtitles with times below 10000 minutes.")
    return total * 1000 + int(fraction.ljust(3, "0"))


def clean(line):
    # Keep words inside styling and voice tags. A ruby pronunciation would
    # otherwise be sung twice. Decode entities only after removing markup.
    line = re.sub(r"<rt(?:\s[^<>]*)?>[^<]*</rt>", "", line, flags=re.I)
    line = re.sub(r"<br\s*/?>", " ", line, flags=re.I)
    line = re.sub(r"\{\\[^{}]*\}", "", line)
    line = html.unescape(_TAG.sub("", line)).replace("\u200b", "")
    line = re.sub(r"\[[^\[\]]*\]|[♪♫♬]", " ", line)
    return " ".join(line.split())


def captions(text, *, required=False):
    """Return (start ms, end ms, words) or None for ordinary lyric text."""
    if not required and "-->" not in text and not text.lstrip("\ufeff \t\r\n").startswith("WEBVTT"):
        return None
    text = text.lstrip("\ufeff \t\r\n").replace("\r\n", "\n").replace("\r", "\n")
    webvtt = bool(_HEADER.fullmatch(text.partition("\n")[0]))
    if not required and not webvtt and not _CUE.search(text):
        return None
    if "\x00" in text:
        raise ValueError("Choose a text subtitle file.")
    cues = []
    previous = []
    prior_start = prior_end = -1
    for block in re.split(r"\n[ \t]*\n", text):
        lines = [line.strip() for line in block.splitlines() if line.strip()]
        if not lines or _META.fullmatch(lines[0]):
            continue
        if _HEADER.fullmatch(lines[0]):
            # Some caption exports omit the blank line after the header.
            lines = lines[next((i for i, line in enumerate(lines) if "-->" in line), len(lines)):]
            if not lines:
                continue
        if "-->" not in lines[0]:
            lines.pop(0)  # SRT sequence number or WebVTT cue identifier
        match = _CLOCK.fullmatch(lines[0]) if lines else None
        if not match or any(_CLOCK.fullmatch(line) for line in lines[1:]):
            raise ValueError("Check the subtitle times and leave a blank line between cues.")
        start, end = map(millis, match.groups())
        if end <= start or start < prior_start:
            raise ValueError("Check the start, end and order of the subtitle times.")
        prior_start = start
        body = [s for line in lines[1:] if (s := clean(line)) and any(c.isalnum() for c in s)]
        if not body:
            continue
        fresh = body
        if cues and start <= prior_end + 120:
            # Rolling captions often retain the preceding line above a new
            # one. Preserve separate, repeated words at successive beats.
            if body == previous and start < prior_end:
                fresh = []
            elif webvtt and body != previous and len(body) > 1:
                # Limit the overlap search to the few rows normally visible.
                for n in range(min(4, len(previous), len(body) - 1), 0, -1):
                    if previous[-n:] == body[:n]:
                        fresh = body[n:]
                        break
        previous, prior_end = body, end
        words = join_lines(fresh)
        if cues and (not words or cues[-1][0] == start):
            at, until, prior = cues[-1]
            cues[-1] = (at, max(until, end), join_lines([prior, words]))
        else:
            cues.append((start, end, words))
    if not cues:
        raise ValueError("No sung words found. Choose subtitles containing the lyrics.")
    return cues


def join_lines(lines):
    """Wrap ordinary subtitle lines together. Keep separate backing cues."""
    result = []
    for words in lines:
        if not words:
            continue
        backing = words.startswith("(") and words.endswith(")")
        if result and not backing and not result[-1].endswith(")"):
            result[-1] += " " + words
        else:
            result.append(words)
    return "\n".join(result)


def as_lyrics(cues, stamp):
    """Keep real gaps on the timeline, including the end of the last cue."""
    active_end = 0
    rows = []
    for i, (start, end, words) in enumerate(cues):
        rows.extend(f"[{stamp(start)}]{line}" for line in words.splitlines())
        active_end = max(active_end, end)
        if i + 1 == len(cues) or cues[i + 1][0] - active_end >= 600:
            rows.append(f"[{stamp(active_end)}]")
    return "\n".join(rows)


def render(rows, *, webvtt, duration=0):
    """Use the next distinct timestamp as the end. Blank cues clear the screen."""
    def clock(ms):
        hour, rest = divmod(ms, 3600000)
        minute, rest = divmod(rest, 60000)
        second, fraction = divmod(rest, 1000)
        separator = "." if webvtt else ","
        return f"{hour:02d}:{minute:02d}:{second:02d}{separator}{fraction:03d}"

    slots = [(ms, [html.escape(line, quote=False) for _, line in group if line])
             for ms, group in groupby(rows, key=lambda item: item[0])]
    blocks = []
    for i, (start, lines) in enumerate(slots):
        if not lines:
            continue
        end = slots[i + 1][0] if i + 1 < len(slots) else start + 4500
        if duration > 0:
            end = min(end, round(duration * 1000))
        if end <= start:
            raise ValueError(f"A lyric starts at {clock(start)}, past the end of the song.")
        timing = f"{clock(start)} --> {clock(end)}"
        blocks.append("\n".join([str(len(blocks) + 1), timing, *lines]))
    return ("WEBVTT\n\n" if webvtt else "") + "\n\n".join(blocks) + "\n"
