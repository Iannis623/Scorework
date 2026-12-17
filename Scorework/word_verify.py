"""Cross-check uncertain automatic English lyrics using a second local reader.

The second transcript is free-running. Only propose short substitutions
between matching words. Keep the primary timing and ask the independent CTC
letter model to resolve conflicts. Reviewed lyrics never enter this pass.
"""

from collections import Counter
import difflib
import re
import numpy as np
import align_words
import word_edits as we


def key(word):
    return we.clean(word).replace("'", "")


def likelihood(probs, words):
    """Best CTC path with a modest per-letter adjustment for the blank prior."""
    chars = "|".join(re.sub("[^A-Z]", "", word.upper()) for word in words)
    if not chars or len(chars) > min(90, len(probs)):
        return None
    symbols = np.zeros(2 * len(chars) + 1, dtype=int)
    symbols[1::2] = [align_words.LABELS.index(ch) for ch in chars]
    state = np.full(len(symbols), -1.0e5)
    state[0] = 0
    jump = (symbols[2:] != symbols[:-2]) & (symbols[2:] != 0)
    for frame in probs[:, symbols]:
        choices = state.copy()
        choices[1:] = np.maximum(state[1:], state[:-1])
        choices[2:] = np.maximum(choices[2:], np.where(jump, state[:-2], -1.0e5))
        state = choices + frame
    best = max(state[-2:])
    if not np.isfinite(best) or best < -1.0e4:
        return None
    return float(best + 2.1 * len(chars))


def candidates(words, sections, probs):
    if not words or probs is None or not len(probs):
        return
    mid = np.array([0.5 * (w["start"] + w["end"]) for w in words])
    if (np.diff(mid) < 0).any():
        return
    for part in sections:
        lo, hi = np.searchsorted(mid, [part["start"], part["end"]])
        chunk = words[lo:hi]
        heard = we.TOKEN.findall(part["text"])
        if len(chunk) < 6 or max(len(chunk), len(heard)) > 600:
            continue
        old = [key(q["word"]) for q in chunk]
        new = [key(w) for w in heard]
        alignment = difflib.SequenceMatcher(None, old, new, autojunk=False)
        ratio = alignment.ratio()
        # A long stretch with little agreement can belong to a different
        # repeat or a dense group vocal. Leave that to the comparison dialog.
        if ratio < 0.66:
            continue
        for op, i, j, a, b in alignment.get_opcodes():
            if op != "replace" or j - i > 4 or b - a > 4:
                continue
            group = chunk[i:j]
            if any(
                w.get("backing")
                or w.get("reviewed")
                or w.get("response")
                or "line" in w
                for w in group
            ):
                continue
            if any(
                q["word"].endswith((".", "?", "!")) or r["start"] - q["end"] > 0.72
                for q, r in zip(group, group[1:])
            ):
                continue
            start = group[0]["start"]
            end = group[-1]["end"]
            if not max(0.105 * (b - a), 0.12) <= end - start <= 5:
                continue
            if j - i > b - a and end - start > 1.65 * (b - a):
                continue
            if j - i != b - a and any(w.get("pitch") is not None for w in group):
                continue
            # Keep extremely short transitions and unrelated material intact.
            if not all(old[i:j]) or not all(new[a:b]):
                continue
            region = probs[max(0, round(start * 50) - 11) : round(end * 50) + 10]
            before = likelihood(region, old[i:j])
            after = likelihood(region, new[a:b])
            if before is None or after is None:
                continue
            confidence = float(np.mean([w.get("confidence", 0.82) for w in group]))
            if not np.isfinite(confidence):
                continue
            yield dict(
                first=int(lo + i),
                last=int(lo + j),
                start=start,
                end=end,
                tokens=heard[a:b],
                pattern=(tuple(old[i:j]), tuple(new[a:b])),
                confidence=confidence,
                advantage=after - before,
            )


def spelling(words, tokens):
    values = list(tokens)
    for i, word in enumerate(values):
        original = words[min(i, len(words) - 1)]["word"]
        if (len(words) == len(tokens) or i == 0) and original[:1].isupper():
            values[i] = word[:1].upper() + word[1:]
        if len(words) == len(tokens) or i == len(tokens) - 1:
            punctuation = re.search(
                r"[.,?!;:]+$", (words[-1] if i == len(tokens) - 1 else words[i])["word"]
            )
            if punctuation:
                values[i] += punctuation[0]
    return values


def repair(words, sections, probs, env):
    found = list(candidates(words, sections, probs))
    # Recurring disagreements matter most when at least one instance clearly
    # supports the replacement acoustically. Never infer a new verse here.
    count = Counter(x["pattern"] for x in found)
    strong = {x["pattern"] for x in found if x["advantage"] >= 4}
    result = []
    cursor = 0
    changes = 0
    for choice in found:
        i, j = choice["first"], choice["last"]
        if i < cursor:
            continue
        old = words[i:j]
        repeats = count[choice["pattern"]]
        stable = repeats >= 3 and choice["pattern"] in strong
        advantage = choice["advantage"] + min(4, 4 * (repeats - 1)) - 0.8 * (j - i - 1)
        need = max(1.0, 3.0 + 12 * (choice["confidence"] - 0.72))
        if not stable and advantage < need:
            continue
        a, b = choice["start"], choice["end"]
        tokens = spelling(old, choice["tokens"])
        if len(tokens) == j - i:
            replace = [dict(w, word=token) for w, token in zip(old, tokens)]
        else:
            sizes = np.array(
                [max(1, len(re.findall("[aeiouy]+", w.lower()))) for w in tokens]
            )
            edges = align_words.locate(tokens, sizes, probs, a, b, env)
            if np.min(np.diff(edges)) < 0.075:
                continue
            replace = [
                dict(word=w, start=round(float(l), 4), end=round(float(r), 4))
                for w, l, r in zip(tokens, edges, edges[1:])
            ]
        for updated in replace:
            updated["recovered"] = "second_reader"
            # Do not keep a primary decoder's likelihood for a different text.
            updated.pop("confidence", None)
        result.extend(words[cursor:i])
        result.extend(replace)
        changes += len(replace)
        cursor = j
    return result + words[cursor:], changes
