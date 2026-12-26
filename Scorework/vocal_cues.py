"""Editable karaoke lines. A parenthesized line is sung on the response track."""

from difflib import SequenceMatcher
import json
import re
import numpy as np
import align_words
import lyric_rhythm

STAMP = re.compile(r"^\[(\d+):(\d{1,2}(?:\.\d+)?)\](.*)$")


def lines(text):
    cues = []
    for i, line in enumerate(text.splitlines(), 1):
        m = STAMP.match(line.strip())
        if not m:
            if not line.strip() or re.match(r"^\[[a-z]+:", line.strip(), re.I):
                continue
            raise ValueError(f"Expected [mm:ss.xx] on lyric line {i}.")
        a = int(m[1]) * 60 + float(m[2])
        content = m[3].strip()
        if cues and a < cues[-1][0]:
            raise ValueError(f"Out-of-order lyric line {i}.")
        backing = content.startswith("(") and content.endswith(")")
        cues.append((a, content.strip("()") if backing else content, backing))
    return cues


def timestamp(t):
    m, s = divmod(round(t * 100), 6000)
    return f"[{m:02}:{s // 100:02}.{s % 100:02}]"


def from_words(words):
    from lyrics import group_words

    return [
        (g[0]["start"], " ".join(w["word"] for w in g), g[0].get("backing", False))
        for g in group_words(words)
    ]


def to_lrc(cues):
    return "".join(
        timestamp(t) + ("(" + text + ")" if back else text) + "\n"
        for t, text, back in cues
    )


def matching_line(priors, parts, start, limit, backing):
    """Only reuse attacks belonging to these words and this vocal part."""
    from word_edits import clean

    keys = [clean(w) for w in parts]
    for i, w in enumerate(priors):
        if abs(w["start"] - start) > 0.02:
            continue
        line = priors[i : i + len(parts)]
        if (
            all(start - 0.02 <= p["start"] < limit - 0.04
                and bool(p.get("backing")) == backing for p in line)
            and [clean(p.get("word", "")) for p in line] == keys
        ):
            return line
    return []


def saved_timing(previous):
    """Look up completed vocal lines by their printed time and vocal part."""
    if not previous:
        return {}
    source = previous / "Words.json"
    try:
        if source.is_symlink() or source.stat().st_size > 12_000_000:
            return {}
        words = json.loads(source.read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError):
        return {}
    by_line = {}
    for w in words if isinstance(words, list) else ():
        if not isinstance(w, dict) or type(w.get("line")) is not int:
            return {}
        if (not isinstance(w.get("word"), str) or not w["word"].strip()
                or not all(type(w.get(k)) in (int, float) for k in ("start", "end"))
                or not 0 <= w["start"] < w["end"] < 86400):
            return {}
        by_line.setdefault(w["line"], []).append(w)
    index = {}
    for line in by_line.values():
        first = line[0]
        part = bool(first.get("backing"))
        key = timestamp(first["start"]), part
        if (key in index or len(line) > 400
                or any(bool(w.get("backing")) != part for w in line)
                or any(a["end"] != b["start"] for a, b in zip(line, line[1:]))):
            index[key] = None
        else:
            index[key] = line
    ready = {}
    next_start = {}
    for key, line in sorted(index.items(), key=lambda item: item[1][0]["start"] if item[1] else -1,
                            reverse=True):
        if line:
            part = key[1]
            ready[key] = line, next_start.get(part, float("inf"))
            next_start[part] = line[0]["start"]
    return ready


def saved_attacks(prior, parts, sizes, start, limit):
    """Reusing a saved performance must not move every unchanged word."""
    from word_edits import clean

    if not prior:
        return None
    line, following = prior
    if (len(parts) > 400 or abs(line[0]["start"] - start) > 0.0051
            or line[-1]["end"] > limit or line[-1]["end"] - start < 0.13):
        return None
    before = [w["word"] for w in line]
    points = [w["start"] for w in line] + [line[-1]["end"]]
    old, new = [clean(w) for w in before], [clean(w) for w in parts]
    if old == new:
        return points
    # A moved/merged cue or unrelated text needs a fresh alignment. A
    # correction inside a recognized line keeps both surrounding attacks.
    if following < limit - 0.01:
        return None
    matching = SequenceMatcher(None, old, new, autojunk=False)
    if sum(n for _, _, n in matching.get_matching_blocks()) * 2 < max(len(old), len(new)):
        return None
    if len(before) == len(parts):
        return points
    edges = [round(t * 1000) for t in points]
    if edges[-1] - edges[0] < 65 * len(parts):
        return None
    times, _ = lyric_rhythm.boundaries(before, parts, edges, sizes.tolist(), 65)
    return [t / 1000 for t in times]


def prepare(cues, env, probs, dictionary, priors=(), *, saved=None):
    from singing import VOWELS, phones

    words = []
    threshold = max(0.001, np.percentile(env, 99.5) * 0.11)
    from scipy import ndimage

    active = ndimage.maximum_filter1d(env, 12) > threshold
    for i, (start, line, backing) in enumerate(cues):
        parts = [s for s in line.split() if re.search("[a-zA-Z]", lyric_rhythm.spoken(s))]
        if not parts:
            continue
        if start >= len(env) / 100:
            raise ValueError("A lyric starts after the end of the recording.")
        limit = min(
            start + 10,
            len(env) / 100,
            next(
                (t for t, s, b in cues[i + 1 :] if b == backing or not s), float("inf")
            ),
        )
        if limit - start < 0.1:
            continue
        sizes = np.array(
            [
                max(1, sum(p in VOWELS for p in phones(word, dictionary)))
                for word in parts
            ]
        )
        # Do not let a response consume an unrelated phrase.
        if backing:
            limit = min(
                limit,
                start + min(5.0, 1.5 + sizes.sum() * 0.55),
                next((t + 0.1 for t, s, b in cues[i + 1 :] if s and not b), limit),
            )
        else:
            answer = next(
                (t for t, s, b in cues[i + 1 :] if b and start < t < limit), None
            )
            if answer is not None:
                limit = min(limit, answer + 0.52)
        if saved:
            times = saved_attacks(saved.get((timestamp(start), backing)), parts, sizes, start, limit)
            if times is not None:
                words.extend(dict(word=w, start=times[k], end=times[k + 1], line=i, backing=backing)
                             for k, w in enumerate(parts))
                continue
        matched = matching_line(priors, parts, start, limit, backing)
        prior = np.array([w["start"] for w in matched]) if matched else None
        # A breath inside a line is not the final release. Check for the
        # last recognized attack before searching for the trailing silence.
        earliest = start + 0.19 * sizes.sum()
        if matched:
            earliest = max(earliest, matched[-1]["start"] + 0.14)
        stop = round(100 * min(earliest, limit - 0.02))
        while stop < int(limit * 100) and active[stop : stop + 22].any():
            stop += 1
        end = min(limit - 0.02, max(start + 0.16, stop / 100 - 0.045))
        if end - start < 0.13:
            continue
        sounds = [lyric_rhythm.spoken(s) for s in parts]
        if callable(probs):
            # A saved draft with only in-place corrections doesn't need
            # another alignment model pass over the whole recording.
            probs = probs()
        times = align_words.locate(sounds, sizes, probs, start, end, env, prior)
        if prior is not None and any(w.get("recovered") == "refrain" for w in matched):
            import refrains
            times = refrains.boundaries(times, parts, matched)
        for k, w in enumerate(parts):
            words.append(
                dict(
                    word=w,
                    start=round(float(times[k]), 3),
                    end=round(float(times[k + 1]), 3),
                    line=i,
                    backing=backing,
                )
            )
    return words
