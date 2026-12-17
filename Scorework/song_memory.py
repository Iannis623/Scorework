"""Per-song nearest-neighbour lyric adaptation. Fit only to this track's automatic words."""

from difflib import SequenceMatcher
from collections import defaultdict
import numpy as np
from scipy import signal
from second_pass import key


def agree(words, alternatives):
    # Use aligned alternatives to build a phrase vocabulary for this song.
    tokens = list(map(key, words))
    votes = defaultdict(list)
    echoes = []
    for take in alternatives:
        new = list(map(key, take))
        for op, i, j, a, b in SequenceMatcher(
            None, tokens, new, autojunk=False
        ).get_opcodes():
            if op == "replace" and j - i == b - a and 1 <= j - i <= 3:
                if (
                    max(
                        abs(x["start"] - y["start"])
                        for x, y in zip(words[i:j], take[a:b])
                    )
                    < 1.2
                ):
                    votes[i, j, tuple(new[a:b])].append(take[a:b])
            if op == "insert" and 1 <= b - a <= 4 and i < len(words):
                if new[a:b] == tokens[i : i + b - a] and new[a:b] == new[b : b + b - a]:
                    i += b - a
                    a, b = b, b + (b - a)
                if i >= len(words) or new[a:b] != tokens[i - (b - a) : i]:
                    continue
                start = take[a]["start"]
                if (
                    start >= words[i - 1]["start"] + 0.6
                    and words[i]["start"] > take[b - 1]["start"] + 0.45
                    and min(w["confidence"] for w in take[a:b]) > 0.65
                ):
                    echoes.extend(dict(w, backing=True) for w in take[a:b])
    out = [dict(w) for w in words]
    for (i, j, proposal), takes in votes.items():
        low = min(w["confidence"] for w in words[i:j])
        conf = np.mean([w["confidence"] for take in takes for w in take])
        if low > 0.70 or conf < low + 0.12:
            continue
        if len(takes) > 1 and conf > 0.58:
            for w, new in zip(out[i:j], takes[0]):
                w.update(word=new["word"], confidence=new["confidence"])
        elif (
            j - i == 1
            and conf > 0.84
            and proposal[0] in tokens
            and i
            and j < len(tokens)
        ):
            # A higher-confidence pronunciation is also present elsewhere in the recording.
            for k in range(1, len(out) - 1):
                if (
                    tokens[k - 1 : k + 2] == tokens[i - 1 : i + 2]
                    and words[k]["confidence"] < 0.7
                ):
                    out[k].update(word=takes[0][0]["word"], confidence=float(conf))
    for w in echoes:
        if not any(
            abs(w["start"] - p["start"]) < 0.32 and key(p) == key(w) for p in out
        ):
            out.append(w)
    return sorted(out, key=lambda w: w["start"])


def learn(words, x):
    """Learn templates from sustained tokens. Search only untranscribed gaps."""
    if len(x) < 32000 or len(words) < 3:
        return words
    x = signal.resample_poly(x, 441, 640)
    _, t, z = signal.stft(x, 11025, nperseg=1024, noverlap=583)
    feat = np.log1p(1400 * np.abs(z[:360]).T.reshape(len(t), 90, 4).mean(-1))
    feat -= feat.mean(0)
    feat /= np.maximum(np.linalg.norm(feat, axis=1, keepdims=True), 2.0)
    n = 34
    ids = list(map(key, words))
    examples = defaultdict(list)
    gaps = []
    for i, w in enumerate(words[:-1]):
        d = words[i + 1]["start"] - w["start"]
        if d >= 2.0 and (w["confidence"] >= 0.67 or ids.count(ids[i]) >= 3):
            start = np.searchsorted(t, w["start"])
            if start + n <= len(t):
                examples[ids[i]].append((start, w))
        if d >= 3.15:
            gaps.append(
                (
                    i,
                    max(w["end"] + 0.18, w["start"] + 1.68),
                    words[i + 1]["start"] - 1.25,
                )
            )
    result = list(words)
    # Require either independent examples of an ending, or a strong match
    # to an isolated interjection. Short, ambiguous syllables are excluded.
    for i, a, b in gaps:
        if b <= a:
            continue
        best = {}
        for label, pool in examples.items():
            echo = label == ids[i] and len(pool) >= 3
            if not echo and label not in {
                "oh",
                "ooh",
                "ah",
                "yeah",
                "hey",
                "woah",
                "whoa",
                "oooh",
                "uh",
                "ha",
                "la",
                "na",
            }:
                continue
            u, v = np.searchsorted(t, [a, b])
            section = feat[u : v + n]
            if len(section) < n:
                continue
            for k, w in pool:
                if w is words[i] or abs(w["start"] - a) < 2:
                    continue
                sim = (
                    signal.correlate(
                        section, feat[k : k + n], mode="valid", method="fft"
                    ).ravel()
                    / n
                )
                j = int(sim.argmax())
                when = t[u + j]
                if sim[j] < (0.74 if echo else 0.675) or (
                    echo and when > words[i]["start"] + 2.6
                ):
                    continue
                if label not in best or sim[j] > best[label][0]:
                    best[label] = (sim[j], when, w, echo)
        for sim, when, w, echo in sorted(
            best.values(), reverse=True, key=lambda v: v[0]
        ):
            if any(abs(q["start"] - when) < 1.17 for q in result):
                continue
            result.append(
                dict(
                    word=w["word"].strip("(),.!?"),
                    start=round(float(when), 3),
                    end=round(float(when + 1.25), 3),
                    confidence=round(float(sim), 3),
                    backing=echo,
                )
            )
    result.sort(key=lambda w: w["start"])
    # Split clearly repeated multi-word responses into their own vocal part.
    keys = list(map(key, result))
    for i, w in enumerate(result):
        for size in (3, 2):
            if (
                i >= size
                and keys[i - size : i] == keys[i : i + size]
                and 1.0 < w["start"] - result[i - size]["start"] < 3.0
            ):
                for q in result[i : i + size]:
                    q["backing"] = True
                break
    return result
