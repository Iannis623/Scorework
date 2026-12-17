"""Verify nearby changed words together, with their actual final neighbours."""

from bisect import bisect_right
import soundfile as sf
from singing import RATE
import word_edits as we
import word_review


def groups(cuts):
    """Keep checks brief, even for an entire rewritten verse."""
    group = []
    start = end = 0.0
    for i, cut in enumerate(cuts):
        if not we.check_english(cut):
            continue
        a, b = we.audible_span(cut)
        if group and (len(group) == 6 or b - start > 8.0 or a - end > 1.30):
            if len(group) > 1:
                yield group
            group = []
        if not group:
            start = a
        end = b
        group.append(i)
    if len(group) > 1:
        yield group


def excess(transcript, targets):
    """Flag extra occurrences without assuming the reader or singer is wrong.

    The surrounding line can also contain a word that wasn't edited.
    """
    words = word_review.sound_key(transcript)
    patterns = [word_review.sound_key(t) for t in targets]
    counts = []
    for pattern in patterns:
        found = pos = 0
        while pattern and pos + len(pattern) <= len(words):
            if words[pos : pos + len(pattern)] == pattern:
                pos += len(pattern)
                found += 1
            else:
                pos += 1
        # A phrase like "summer moon" also accounts for one "moon".
        expected = sum(
            1
            for phrase in patterns
            for i in range(len(phrase) - len(pattern) + 1)
            if phrase[i : i + len(pattern)] == pattern
        )
        counts.append(max(0, found - expected))
    return counts


def matched(transcript, targets):
    """Count complete words in order, never credit one token to two edits.

    Check both directions. Ambiguous repeats and reversed words are shown
    for listening rather than assigning a hit to an arbitrary cut.
    """
    words = word_review.sound_key(transcript)
    patterns = [word_review.sound_key(t) for t in targets]

    def scan(tokens, phrases):
        start = 0
        found = []
        for phrase in phrases:
            for i in range(start, len(tokens) - len(phrase) + 1):
                if phrase and tokens[i : i + len(phrase)] == phrase:
                    found.append(True)
                    start = i + len(phrase)
                    break
            else:
                found.append(False)
        return found

    forward = scan(words, patterns)
    backward = scan(words[::-1], [p[::-1] for p in patterns[::-1]])[::-1]
    return [a and b for a, b in zip(forward, backward)]


def audit(paths, cuts, rendered, reader, tell):
    # A previous export may have used a different word in the next slot.
    for cut in cuts:
        cut.pop("line_check", None)
    if reader is None:
        return
    sets = list(groups(cuts))
    if not sets:
        return
    ends = [b for _, b, _ in rendered]
    total = sf.info(paths[0]).frames
    for index, ids in enumerate(sets):
        tell(
            90 + int(3 * index / len(sets)),
            f"Checking the edited line  ·  {index + 1} of {len(sets)}",
        )
        first = we.audible_span(cuts[ids[0]])[0]
        last = we.audible_span(cuts[ids[-1]])[1]
        start = max(0, round(first * RATE) - round(1.30 * RATE))
        end = min(total, round(last * RATE) + round(1.18 * RATE))
        layers = [
            sf.read(path, start=start, stop=end, dtype="float32", always_2d=True)[0]
            for path in paths
        ]
        for j in range(bisect_right(ends, start), len(rendered)):
            a, b, tracks = rendered[j]
            if a >= end:
                break
            left, right = max(start, a), min(end, b)
            for old, part in zip(layers, tracks):
                old[left - start : right - start] = part[left - a : right - a]
        targets = [cuts[i]["new"] for i in ids]
        # Neither the transcript nor the target words condition the reader.
        mix = matched(reader.decode(layers[0]), targets)
        vocal = matched(reader.decode(sum(layers[1:])), targets)
        for j, i in enumerate(ids):
            cuts[i]["line_check"] = dict(
                mix=mix[j],
                vocal=vocal[j],
                alone=cuts[i].get("recognized", {}).get("alone"),
                count=len(ids),
                mix_hits=sum(mix),
                vocal_hits=sum(vocal),
            )
