"""Editable karaoke lines. A parenthesized line is sung on the response track."""

import re
import numpy as np
import align_words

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
    rows = []
    for w in words:
        if rows:
            prev = rows[-1][-1]
            gap = w["start"] - prev["start"]
            cut = (
                w.get("backing", False) != prev.get("backing", False)
                or gap > 1.55
                or w["start"] - prev["end"] > 0.75
                or len(rows[-1]) >= 10
                or prev["word"].endswith((".", "?", "!"))
                or w["start"] - rows[-1][0]["start"] > 5.8
            )
        if not rows or (cut and w["start"] > rows[-1][0]["start"] + 0.12):
            rows.append([])
        rows[-1].append(w)
    return [
        (g[0]["start"], " ".join(w["word"] for w in g), g[0].get("backing", False))
        for g in rows
    ]


def to_lrc(cues):
    return "".join(
        timestamp(t) + ("(" + text + ")" if back else text) + "\n"
        for t, text, back in cues
    )


def prepare(cues, env, probs, dictionary, priors=()):
    from singing import VOWELS, phones

    words = []
    threshold = max(0.001, np.percentile(env, 99.5) * 0.11)
    from scipy import ndimage

    active = ndimage.maximum_filter1d(env, 12) > threshold
    for i, (start, line, backing) in enumerate(cues):
        parts = [s for s in line.split() if re.search("[a-zA-Z]", s)]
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
        stop = round(100 * (start + min(0.19 * sizes.sum(), limit - start - 0.02)))
        while stop < int(limit * 100) and active[stop : stop + 22].any():
            stop += 1
        end = min(limit - 0.02, max(start + 0.16, stop / 100 - 0.045))
        if end - start < 0.13:
            continue
        matched = [w for w in priors if start - 0.12 <= w["start"] < end - 0.04]
        prior = None
        if len(matched) == len(parts) and len(parts) > 1:
            prior = np.array([w["start"] for w in matched])
        times = align_words.locate(parts, sizes, probs, start, end, env, prior)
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
