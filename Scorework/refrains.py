"""Cross-check repeated lead lines using only the isolated vocal recording."""

from difflib import SequenceMatcher
from itertools import islice
import re

import numpy as np
from scipy import signal, ndimage
from second_pass import key


def retime(words, env, spec):
    """Repair a multi-second collapsed timestamp from at least two other takes."""
    if len(env) < 300 or len(spec) != len(env):
        return words, 0, 0
    clean = []
    trimmed = 0
    for i, w in enumerate(words):
        if i + 1 < len(words):
            nxt = words[i + 1]
            if (
                not w.get("backing")
                and not nxt.get("backing")
                and key(w)
                and key(w) == key(nxt)
                and w["end"] - w["start"] < 0.09
                and abs(w["start"] - nxt["start"]) < 0.035
                and w.get("confidence", 0.5) < 0.2
                and nxt.get("confidence", 0.5) > w.get("confidence", 0.5) + 0.22
                and nxt["end"] - nxt["start"] > 0.15
            ):
                trimmed += 1
                continue
        clean.append(w)
    keys = list(map(key, clean))
    valid = 0
    for i, w in enumerate(clean):
        if w["end"] - w["start"] <= 3.35 or w.get("backing") or w.get("recovered"):
            continue
        # A long sustained note needs no repair. Only consider four-word
        # runs with a missing or overlapping neighbour as well as a long gap.
        for start in (i - 2, i - 1, i - 3, i):
            if start < 0 or start + 4 > len(clean):
                continue
            block = clean[start : start + 4]
            seq = keys[start : start + 4]
            if (
                not all(seq)
                or len(set(seq)) < 3
                or any(q.get("backing") for q in block)
            ):
                continue
            if (
                min(q["end"] - q["start"] for q in block) > 0.083
                and np.min(np.diff([q["start"] for q in block])) > 0.05
            ) or min(q.get("confidence", 0.5) for q in block) > 0.38:
                continue
            a = max(0, round((block[0]["start"] - 0.75) * 100))
            b = min(len(env), round((block[-1]["end"] + 0.9) * 100))
            if b - a > 1850:
                continue
            hits = []
            for j in range(len(keys) - 3):
                if abs(j - start) < 4 or keys[j : j + 4] != seq:
                    continue
                other = clean[j : j + 4]
                if any(q.get("backing") or q.get("recovered") for q in other):
                    continue
                t = round(other[0]["start"] * 100) - 23
                end = round(other[-1]["end"] * 100) + 11
                if (
                    t < 0
                    or end > len(spec)
                    or not 112 < end - t < 401
                    or end - t >= b - a
                    or (t < b and end > a)
                ):
                    continue
                clip = spec[t:end]
                scores = signal.fftconvolve(spec[a:b], clip[::-1, ::-1], mode="valid")[
                    :, 0
                ] / len(clip)
                peak = scores.argmax()
                if scores[peak] < max(0.345, np.quantile(scores, 0.94) + 0.098):
                    continue
                shift = (a + int(peak) - t) / 100.0
                times = [q["start"] + shift for q in other] + [other[-1]["end"] + shift]
                hits.append(times)
                if len(hits) >= 8:
                    break
            if len(hits) < 2:
                continue
            values = np.array(hits)
            center = np.median(values, axis=0)
            keep = np.max(abs(values[:, 1:4] - center[1:4]), axis=1) < 0.53
            if keep.sum() < 2:
                continue
            pos = np.median(values[keep], axis=0)
            if np.max(abs(np.array([q["start"] for q in block]) - pos[:-1])) < 1.6:
                continue
            # Find the first sustained attack nearby. Neighbouring timestamps
            # are hard limits, even when the matched example is a longer take.
            left = max(0, round((pos[0] - 0.43) * 100))
            right = min(len(env), round((pos[0] + 0.43) * 100))
            if right - left < 16:
                continue
            sig = ndimage.uniform_filter1d(env[left:right], 6)
            above = np.flatnonzero(sig > 0.39 * np.quantile(sig, 0.84))
            if len(above) and above[0] >= 6:
                pos[0] = (left + above[0] - 1) / 100
            pos[0] = max(pos[0], 0.0, clean[start - 1]["end"] if start else 0.0)
            pos[-1] = min(
                pos[-1],
                len(env) / 100,
                clean[start + 4]["start"] if start + 4 < len(clean) else len(env) / 100,
            )
            if np.min(np.diff(pos)) < 0.095:
                continue
            if np.max(np.diff(pos)) > 2.91:
                continue
            for n, q in enumerate(block):
                clean[start + n] = dict(
                    q,
                    start=round(float(pos[n]), 3),
                    end=round(float(pos[n + 1]), 3),
                    recovered="timing",
                )
            valid += len(block)
            break
    return clean, valid, trimmed


def candidates(words, repeats):
    """Consider only separate, overlapping-in-content takes of the same line."""
    used = []
    for a, b, offsets in repeats:
        if len(offsets) < 3 or not 540 < b - a < 1920 or a < 39:
            continue
        if any(min(b, r) - max(a, l) > 0.5 * min(b - a, r - l) for l, r in used):
            continue
        groups = []
        for shift in offsets:
            left = (a + shift - 32) / 100
            right = (b + shift + 78) / 100
            take = [w for w in words if left <= w["start"] <= right]
            if not 4 <= len(take) <= 52 or any(w.get("backing") for w in take):
                continue
            if any(w.get("recovered") == "repeat" for w in take):
                continue
            groups.append((shift, take))
        if len(groups) < 3:
            continue
        sizes = [len(v) for dt, v in groups]
        if min(sizes) < 0.46 * max(sizes):
            continue
        keys = [tuple(map(key, part)) for dt, part in groups]
        if len(set(keys)) < 2:
            continue
        # A change in one line of a repeated backing arrangement may be intentional.
        similar = [
            SequenceMatcher(None, x, y, autojunk=False).ratio()
            for i, x in enumerate(keys)
            for y in keys[:i]
        ]
        if np.median(similar) < 0.48:
            continue
        used.extend((a + d, b + d) for d, g in groups)
        yield a, b, groups


def ensemble(tracks):
    """Reduce interference by combining spectral magnitudes across repeats."""
    freq, _, spec = signal.stft(np.stack(tracks), fs=16000, nperseg=848, noverlap=704)
    mags = np.abs(spec)
    logs = np.log(1.0e-6 + mags)
    high = np.mean(mags[:, freq > 5600].sum(1) / np.maximum(1e-6, mags.sum(1)), axis=1)
    common = np.median(logs, axis=0)
    cost = np.mean(np.abs(logs - common), axis=(1, 2))
    primary = int((cost - 0.36 * high).argmin())
    gain = np.exp(np.clip(0.85 * (common - logs[primary]), -2.0, 1.0))
    return signal.istft(spec[primary] * gain, fs=16000, nperseg=848, noverlap=704)[1][
        : len(tracks[0])
    ]


def words_from(result, start, scale):
    out = []
    for segment in result["segments"]:
        if segment["avg_logprob"] < -1.12 or segment["compression_ratio"] > 2.42:
            continue
        for w in segment["words"]:
            word = w["word"].strip()
            if key(dict(word=word)):
                out.append(
                    dict(
                        word=word,
                        start=start + scale * (w["start"] - 0.3),
                        end=start + scale * (w["end"] - 0.3),
                        confidence=float(w["probability"]),
                    )
                )
    return out


def agreement(runs):
    """Require the same sequence of words in two unprompted decodes."""
    for i, first in enumerate(runs):
        if not first or len(first) < 4:
            continue
        keys = tuple(map(key, first))
        if len(set(keys)) < 3:
            continue
        for second in runs[i + 1 :]:
            if keys != tuple(map(key, second)):
                continue
            if min(average(first), average(second)) < 0.7:
                continue
            if max(average(first), average(second)) < 0.8:
                continue
            return [
                dict(
                    a,
                    confidence=round(0.5 * (a["confidence"] + b["confidence"]), 3),
                    start=0.5 * (a["start"] + b["start"]),
                    end=0.5 * (a["end"] + b["end"]),
                )
                for a, b in zip(first, second)
            ]
    return []


def average(block):
    return sum(w.get("confidence", 0.5) for w in block) / max(1, len(block))


def reconcile(words, groups, proposal):
    """Keep local cue times on matching words, including long intros and holds."""
    if not proposal:
        return words, 0
    target = list(map(key, proposal))
    score = average(proposal)
    updates = {}
    prior = {}
    total = 0
    for shift, take in groups:
        keys = list(map(key, take))
        if target == keys or score < average(take) + 0.032:
            continue
        match = SequenceMatcher(None, keys, target, autojunk=False)
        if match.ratio() < 0.49:
            continue
        anchors = {}
        changed = []
        uncertain = False
        differences = []
        for op, a, b, c, d in match.get_opcodes():
            if op == "equal":
                anchors.update((c + i, take[a + i]) for i in range(b - a))
            else:
                differences.append((a, b, c, d))
                changed.extend(take[a:b])
                # Don't turn a strongly supported variation into a carbon copy.
                if (
                    b - a >= 2
                    and average(take[a:b]) > 0.94
                    and (not d - c or average(proposal[c:d]) < 0.9)
                ):
                    uncertain = True
        # Mistaken word breaks can be very confident while the word next
        # to them has almost no support. Only overrule such a pair when
        # more than one break is affected and both decodes agree.
        broken = (
            len(differences) >= 2
            and len(take) != len(target)
            and score > 0.84
            and any(
                b - a != d - c
                and any(
                    take[j].get("confidence", 0.5) < 0.42
                    for j in (a - 1, b)
                    if 0 <= j < len(take)
                )
                for a, b, c, d in differences
            )
        )
        if not broken and (
            uncertain
            or (changed and min(v.get("confidence", 0.5) for v in changed) > 0.89)
        ):
            continue
        if not 0 < len(anchors) or len(anchors) < 0.43 * min(len(keys), len(target)):
            continue
        dt = shift / 100
        if abs(take[0]["start"] - proposal[0]["start"] - dt) > 2.35:
            continue
        # Decoders commonly cut a held final vowel several seconds early.
        # Validate its attack instead when the final word itself agrees.
        if len(target) - 1 in anchors and anchors[len(target) - 1] is take[-1]:
            if abs(take[-1]["start"] - proposal[-1]["start"] - dt) > 1.15:
                continue
        elif abs(take[-1]["end"] - proposal[-1]["end"] - dt) > 2.45:
            continue
        if sum(
            abs(proposal[j]["start"] + dt - w["start"]) < 0.72
            for j, w in anchors.items()
        ) < 0.54 * len(anchors):
            continue
        # Decoder timestamps can put the first word of the next phrase at
        # the start of a long rest. Keep the existing attack in that case.
        mapped = []
        for j, cue in enumerate(proposal):
            old = anchors.get(j)
            word = dict(cue, start=cue["start"] + dt, end=cue["end"] + dt)
            if old and (
                not j
                or (
                    old.get("confidence", 0.5) >= 0.5
                    and abs(word["start"] - old["start"]) > 0.65
                )
            ):
                word = dict(old)
            elif old:
                word["word"] = old["word"]
                if j == len(target) - 1:
                    word["end"] = old["end"]
            else:
                word["recovered"] = "refrain"
            if mapped and word["start"] <= mapped[-1]["start"] + 0.049:
                word["start"] = mapped[-1]["start"] + 0.05
            mapped.append(word)
        mapped[0]["start"] = take[0]["start"]
        if (
            len(target) - 1 not in anchors
            and 0 <= take[-1]["end"] - mapped[-1]["end"] <= 1.6
        ):
            mapped[-1]["end"] = take[-1]["end"]
        else:
            mapped[-1]["end"] = min(take[-1]["end"], mapped[-1]["end"])
        if mapped[-1]["end"] <= mapped[-1]["start"]:
            continue
        for j, item in enumerate(mapped):
            if j + 1 < len(mapped):
                item["end"] = min(mapped[j + 1]["start"], item["end"])
            item["start"] = round(float(item["start"]), 3)
            item["end"] = round(max(item["start"] + 0.04, float(item["end"])), 3)
        if any(x["start"] >= y["start"] for x, y in zip(mapped, mapped[1:])):
            continue
        updates[id(take[0])] = mapped
        prior.update((id(q), True) for q in take)
        total += sum(max(b - a, d - c) for a, b, c, d in differences)
    if not updates:
        return words, 0
    result = []
    for w in words:
        if id(w) not in prior:
            result.append(w)
        else:
            result.extend(updates.get(id(w), []))
    if any(a["start"] > b["start"] for a, b in zip(result, result[1:])):
        return words, 0
    return result, total


def reduce_errors(words, groups, app, voice, tell):
    import model_store

    blocks = list(islice(candidates(words, groups), 6))
    if not blocks or not model_store.ready(app, "turbo"):
        return words, 0
    from word_review import Reader

    reader = Reader(app)
    audio = reader.lib.load_audio(str(voice))
    revised = 0
    for index, (a, b, parts) in enumerate(blocks):
        tell(17, f"Comparing sung repeats  ·  {index + 1} of {len(blocks)}")
        regions = [
            audio[(a + shift - 39) * 160 : (b + shift + 103) * 160]
            for shift, g in parts
        ]
        if (
            len(set(map(len, regions))) != 1
            or min(np.std(v) for v in regions) < 0.00015
        ):
            continue
        takes = [(0.12 * v / max(1e-6, v.std())).astype("f") for v in regions]
        group = ensemble(takes)
        attempts = []
        for scale, x in ((0.94, group), (0.78, group), (0.88, takes[0])):
            wave = signal.resample_poly(x, 100, round(scale * 100))
            result = reader.net.transcribe(
                np.pad(wave, (4800, 5600)),
                language="en",
                fp16=False,
                beam_size=3,
                temperature=0,
                word_timestamps=True,
                condition_on_previous_text=False,
            )
            attempts.append(words_from(result, a / 100 - 0.39, scale))
            line = agreement(attempts)
            if line:
                words, n = reconcile(words, parts, line)
                revised += n
                break
    return words, revised


def boundaries(times, words, priors):
    """Keep rapid words supported by both decodes from collapsing to a click.

    The letter aligner can assign part of a very short unstressed syllable to
    either neighbour. Only apply the local time prior within the agreed line.
    """
    if len(words) < 2 or len(priors) != len(words) or len(times) != len(words) + 1:
        return times
    if any(key(w) != key(dict(word=v)) for w, v in zip(priors, words)):
        return times
    result = np.asarray(times, dtype=float).copy()
    for j in range(1, len(words)):
        left, right = priors[j - 1 : j + 1]
        if not any(w.get("recovered") == "refrain" for w in (left, right)):
            continue
        at = right["start"]
        if right.get("confidence", 0.5) < 0.68 or abs(at - times[j]) > 0.28:
            continue
        target = 0.64 * at + 0.36 * times[j]
        if at - left["start"] > 0.72 or right["end"] - at > 0.85:
            continue
        if result[j - 1] + 0.128 < target < result[j + 1] - 0.128:
            result[j] = target
    return result.tolist()


def squeezed(words, probs, env):
    """Check compressed word timestamps against a local consonant cluster."""
    import align_words

    if probs is None or len(probs) < 10:
        return words, 0
    out = list(words)
    count = 0
    for j in range(1, len(words)):
        prev, w = out[j - 1 : j + 1]
        if prev.get("backing") != w.get("backing"):
            continue
        gap = w["start"] - prev["end"]
        consonants = re.match(r"[^aeiouy]{2,}", key(w))
        if not consonants or not (
            0.48 < gap < 1.6 and w["end"] - w["start"] < 0.21 and len(key(w)) >= 4
        ):
            continue
        left = round(50 * max(prev["start"] + 0.145, prev["end"] - 0.18))
        right = round(50 * (w["start"] - 0.17))
        if right - left <= 3:
            continue
        a, b = [align_words.LABELS.index(c.upper()) for c in consonants[0][:2]]
        log = probs[left:right]
        if len(log) < 3:
            continue
        first = log.argmax(1)
        options = [
            (log[i, a] + log[k, b], i)
            for i in np.flatnonzero(first == a)
            for k in range(i + 1, min(i + 9, len(log)))
            if first[k] == b
        ]
        if not options:
            continue
        level, i = max(options)
        if level < -3.2:
            continue
        edge = (left + i) / 50 - 0.024
        middle = env[round(edge * 100) : round(w["start"] * 100)]
        if len(middle) < 12 or np.quantile(middle, 0.38) < 0.058 * np.quantile(
            env, 0.96
        ):
            continue
        out[j] = dict(w, start=round(edge, 3))
        if prev["end"] > edge:
            out[j - 1] = dict(prev, end=round(edge, 3))
        count += 1
    return out, count
