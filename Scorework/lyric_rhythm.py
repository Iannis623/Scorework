"""Fit a revised lyric to its original beat in integer ticks or audio frames."""

from difflib import SequenceMatcher
import re

from word_edits import clean


def spoken(word):
    """Spell short numbers for the English models, leaving cue text intact."""
    if not any(c.isdecimal() for c in word):
        return word
    from word_diction import english_number

    def expand(m):
        left, right = m.span()
        prefix = " " if left and word[left - 1].isalpha() else ""
        suffix = " " if right < len(word) and word[right].isalpha() else ""
        return prefix + english_number(m[0]) + suffix

    return re.sub(r"(?<!\d)\d{1,12}(?!\d)", expand, word)


def boundaries(before, after, starts, weights, minimum):
    """Keep shared word onsets, sharing time only within the changed runs.

    The first attack and release belong to the line. An insertion can borrow
    time from the previous word. Skip an anchor if keeping it would crush a
    later word. Cumulative rounding preserves the exact length of each run.
    """
    count = len(after)
    if not count or len(starts) != len(before) + 1 or len(weights) != count:
        raise ValueError("Check the words and timing of this lyric line.")
    if starts[-1] - starts[0] < minimum * count:
        raise ValueError("Allow more time for the words on this line.")
    anchors = {0: 0}
    old = [clean(w) for w in before]
    new = [clean(w) for w in after]
    prev = 0
    for i, j, n in SequenceMatcher(None, old, new, autojunk=False).get_matching_blocks():
        for k in range(n):
            target, source = j + k, i + k
            earliest = starts[anchors[prev]] + minimum * (target - prev)
            latest = starts[-1] - minimum * (count - target)
            if target and source and earliest <= starts[source] <= latest:
                anchors[target] = source
                prev = target
    anchors[count] = len(before)
    edges = [starts[0]]
    left = 0
    for right in list(anchors)[1:]:
        begin, end = edges[-1], starts[anchors[right]]
        extra = end - begin - minimum * (right - left)
        total = sum(weights[left:right])
        elapsed = 0
        for pos in range(left, right - 1):
            elapsed += weights[pos]
            edges.append(begin + (pos + 1 - left) * minimum + round(extra * elapsed / total))
        edges.append(end)
        left = right
    return edges, anchors


def fit_onsets(starts, minimum):
    """Enforce short articulation floors without moving the phrase endpoints."""
    out = list(starts)
    if sum(minimum) > out[-1] - out[0]:
        raise ValueError("Allow more time for the words on this line.")
    for i in range(len(out) - 2, 0, -1):
        out[i] = min(out[i], out[i + 1] - minimum[i])
    for i in range(1, len(out) - 1):
        out[i] = max(out[i], out[i - 1] + minimum[i - 1])
    return out


def separate_onsets(words):
    """Unstack overlapping lead words inside their original time window."""
    out = list(words)
    i = 0
    while i + 1 < len(words):
        j = i + 1
        end = words[i]["end"]
        while j < len(words) and words[j]["start"] < end:
            end = max(end, words[j]["end"])
            j += 1
        if j > i + 1:
            # Recognition can snap several short syllables to the same
            # attack. Preserve a clear onset even on a very fast passage.
            times = [round(w["start"] * 1000) for w in words[i:j]] + [round(end * 1000)]
            room = min(60, (times[-1] - times[0]) // (j - i))
            if room > 0:
                minimum = [
                    min(room, b - a) if b - a >= 20 else room
                    for a, b in zip(times, times[1:])
                ]
                cuts = fit_onsets(times, minimum)
                for k, (a, b) in enumerate(zip(cuts, cuts[1:]), i):
                    out[k] = dict(words[k], start=a / 1000, end=b / 1000)
        i = j
    return out


def word_frames(units, words, sizes, frames):
    """Keep the original rhythm of a cut, including pickups and long notes."""
    total = sum(n for _, n in units)
    if frames < len(words) or total <= 0:
        raise ValueError("Allow more time for the words on this line.")
    starts = [0]
    elapsed = 0
    for _, n in units:
        elapsed += n
        starts.append(round(elapsed * frames / total))
    if len(units) != len(words):
        starts, _ = boundaries(
            [w for w, _ in units], words, starts, sizes, min(7, frames // len(words))
        )
    # Keep a distinct vowel per syllable. For very tight lines the budget
    # may permit either the normal word floor or the syllable floor alone.
    floors = [max(7, 5 * n) for n in sizes]
    if sum(floors) > frames:
        floors = [5 * n for n in sizes]
    if sum(floors) > frames:
        floors = [min(7, frames // len(words))] * len(words)
    times = fit_onsets(starts, floors)
    return [b - a for a, b in zip(times, times[1:])]
